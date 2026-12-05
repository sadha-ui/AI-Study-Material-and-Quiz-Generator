import streamlit as st
from pypdf import PdfReader
import io
import ollama
import json
import re
import sqlite3
import urllib.request
from datetime import datetime

from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from xml.sax.saxutils import escape


# =========================================================
# CONFIGURATION
# =========================================================

DB_NAME = "quiz_history.db"
MODEL = "llama3.2:3b"

DEFAULT_N8N_URL = "http://localhost:5678/webhook/study-generator"
DEFAULT_A2A_URL = "http://localhost:8000/"


# =========================================================
# DATABASE
# =========================================================

def get_connection():
    return sqlite3.connect(DB_NAME)


def initialize_database():
    with get_connection() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS quiz_history (
                attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                pdf_name TEXT,
                difficulty TEXT,
                total_questions INTEGER,
                correct_answers INTEGER,
                percentage REAL,
                attempted_at TEXT
            )
        """)

        columns = [
            row[1] for row in
            con.execute("PRAGMA table_info(quiz_history)").fetchall()
        ]
        if "subject" not in columns:
            con.execute(
                "ALTER TABLE quiz_history ADD COLUMN subject TEXT DEFAULT 'General'"
            )

        con.execute("""
            CREATE TABLE IF NOT EXISTS generated_outputs (
                output_id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT,
                pdf_name TEXT,
                output_type TEXT,
                content TEXT,
                approval_status TEXT DEFAULT 'Pending',
                created_at TEXT,
                approved_at TEXT
            )
        """)


def save_quiz_attempt(pdf_name, subject, difficulty, total, correct, percentage):
    with get_connection() as con:
        con.execute("""
            INSERT INTO quiz_history (
                pdf_name, subject, difficulty, total_questions,
                correct_answers, percentage, attempted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            pdf_name, subject, difficulty, total, correct, percentage,
            datetime.now().strftime("%d-%m-%Y %I:%M %p")
        ))


def save_generated_output(subject, pdf_name, output_type, content):
    with get_connection() as con:
        cur = con.execute("""
            INSERT INTO generated_outputs (
                subject, pdf_name, output_type, content,
                approval_status, created_at
            ) VALUES (?, ?, ?, ?, 'Pending', ?)
        """, (
            subject, pdf_name, output_type, content,
            datetime.now().strftime("%d-%m-%Y %I:%M %p")
        ))
        return cur.lastrowid


def load_history():
    con = get_connection()
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT * FROM quiz_history ORDER BY attempt_id DESC"
    ).fetchall()
    con.close()
    return [dict(row) for row in rows]


def load_outputs():
    con = get_connection()
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT * FROM generated_outputs ORDER BY output_id DESC"
    ).fetchall()
    con.close()
    return [dict(row) for row in rows]


def update_approval(output_id, status):
    approved_at = (
        datetime.now().strftime("%d-%m-%Y %I:%M %p")
        if status == "Approved" else None
    )
    with get_connection() as con:
        con.execute("""
            UPDATE generated_outputs
            SET approval_status = ?, approved_at = ?
            WHERE output_id = ?
        """, (status, approved_at, output_id))


initialize_database()


# =========================================================
# PDF EXPORT
# =========================================================

def create_pdf(title, content):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        rightMargin=50, leftMargin=50,
        topMargin=50, bottomMargin=50
    )
    styles = getSampleStyleSheet()
    story = [
        Paragraph(escape(title), styles["Title"]),
        Spacer(1, 18)
    ]

    for line in str(content).splitlines():
        clean = line.strip().replace("**", "").replace("*", "")
        clean = clean.lstrip("#").strip()
        if clean:
            story.append(Paragraph(escape(clean), styles["BodyText"]))
            story.append(Spacer(1, 7))

    doc.build(story)
    buffer.seek(0)
    return buffer.getvalue()


# =========================================================
# OLLAMA AND JSON HELPERS
# =========================================================

def ask_ai(system_prompt, user_prompt, json_mode=False):
    args = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "options": {"temperature": 0.1, "num_ctx": 8192}
    }
    if json_mode:
        args["format"] = "json"

    response = ollama.chat(**args)
    return response["message"]["content"]


def parse_json(raw_text):
    text = str(raw_text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise ValueError("The AI response was not valid JSON. Please try again.")


def normalize_question(item):
    if not isinstance(item, dict):
        return None

    question_text = str(
        item.get("question", item.get("Question", ""))
    ).strip()

    raw_options = item.get("options", item.get("Options", {}))
    if isinstance(raw_options, list):
        raw_options = dict(zip(["A", "B", "C", "D"], raw_options[:4]))

    if not isinstance(raw_options, dict):
        return None

    options = {}
    for key, value in raw_options.items():
        letter = str(key).strip().upper()
        match = re.search(r"\b([ABCD])\b", letter)
        if match:
            letter = match.group(1)
        if letter in ["A", "B", "C", "D"]:
            options[letter] = str(value).strip()

    raw_answer = str(
        item.get("answer", item.get("correct_answer", ""))
    ).strip().upper()
    answer_match = re.search(r"\b([ABCD])\b", raw_answer)
    answer = answer_match.group(1) if answer_match else raw_answer

    if (
        not question_text
        or not all(k in options and options[k] for k in ["A", "B", "C", "D"])
        or answer not in ["A", "B", "C", "D"]
    ):
        return None

    return {
        "question": question_text,
        "options": {k: options[k] for k in ["A", "B", "C", "D"]},
        "answer": answer,
        "explanation": str(
            item.get("explanation", "Refer to the uploaded study material.")
        ).strip()
    }


def extract_question_list(data):
    if isinstance(data, list):
        raw_questions = data
    elif isinstance(data, dict):
        raw_questions = data.get("questions", [])
    else:
        raw_questions = []

    result = []
    seen = set()
    for item in raw_questions:
        normalized = normalize_question(item)
        if normalized:
            key = normalized["question"].lower()
            if key not in seen:
                result.append(normalized)
                seen.add(key)
    return result


# =========================================================
# SIMPLE RAG: CHUNKING + RELEVANT TEXT RETRIEVAL
# =========================================================

def split_into_chunks(text, chunk_words=450, overlap=70):
    words = text.split()
    chunks = []
    step = max(1, chunk_words - overlap)

    for start in range(0, len(words), step):
        chunk = " ".join(words[start:start + chunk_words])
        if chunk.strip():
            chunks.append(chunk)
    return chunks


def retrieve_relevant_chunks(query, chunks, top_k=5):
    stop_words = {
        "the", "and", "for", "with", "that", "this", "from", "what",
        "which", "when", "where", "into", "about", "explain", "based",
        "only", "material", "study", "important", "main"
    }
    query_words = {
        w for w in re.findall(r"[a-zA-Z]{3,}", query.lower())
        if w not in stop_words
    }

    scored = []
    for chunk in chunks:
        words = set(re.findall(r"[a-zA-Z]{3,}", chunk.lower()))
        score = len(query_words.intersection(words))
        if score:
            scored.append((score, chunk))

    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        return chunks[:top_k]
    return [chunk for _, chunk in scored[:top_k]]


def get_rag_context(query, chunks):
    return "\n\n".join(retrieve_relevant_chunks(query, chunks))


# =========================================================
# AGENT 1: CONTENT ANALYST
# =========================================================

def content_analyst_agent(context):
    return ask_ai(
        "You are the Content Analyst agent. Use only the supplied retrieved "
        "course material. Create clear study notes with headings and bullet "
        "points. Do not add outside facts. If information is missing, say so.",
        "Create useful exam-oriented study notes from this material:\n\n" + context
    )


# =========================================================
# AGENT 2: QUIZ CREATOR
# =========================================================

def quiz_creator_agent(context, number, difficulty):
    prompt = f"""
Create exactly {number} different multiple-choice questions using ONLY
the study material below.

Difficulty: {difficulty}

Return one JSON object in this exact structure:
{{
  "questions": [
    {{
      "question": "Question text",
      "options": {{
        "A": "First option",
        "B": "Second option",
        "C": "Third option",
        "D": "Fourth option"
      }},
      "answer": "A",
      "explanation": "Why this answer is correct, based on the material"
    }}
  ]
}}

Important:
- Return exactly {number} questions.
- Every question must have four non-empty options A, B, C and D.
- The answer must be only one letter: A, B, C or D.
- Do not repeat questions.
- Do not use facts that are not in the supplied material.
- Return JSON only.

STUDY MATERIAL:
{context}
"""
    raw = ask_ai(
        "You are the Quiz Creator agent. Generate clear, accurate MCQs "
        "strictly from the supplied material. Return valid JSON only.",
        prompt,
        json_mode=True
    )
    return extract_question_list(parse_json(raw))


def generate_quiz_with_retries(context, number, difficulty):
    questions = []
    seen = set()

    for _ in range(4):
        remaining = number - len(questions)
        if remaining <= 0:
            break

        batch = quiz_creator_agent(context, remaining, difficulty)
        for question in batch:
            key = question["question"].lower()
            if key not in seen:
                questions.append(question)
                seen.add(key)

    if len(questions) < number:
        raise ValueError(
            f"The AI created {len(questions)} valid questions, but {number} "
            "were requested. Try 5 questions or upload a PDF with more text."
        )
    return questions[:number]


# =========================================================
# AGENT 3: ACCURACY REVIEWER
# =========================================================

def accuracy_reviewer_agent(questions, context):
    prompt = f"""
You are the Accuracy Reviewer agent. Compare every question and its answer
with the supplied study material.

Return exactly the same number of questions. If a question or answer is not
clearly supported, REWRITE it into a supported question. Do not simply remove it.

Return JSON only:
{{
  "questions": [
    {{
      "question": "Question text",
      "options": {{"A":"...", "B":"...", "C":"...", "D":"..."}},
      "answer": "A",
      "explanation": "Evidence-based explanation",
      "supported": true,
      "review_note": "Short reason"
    }}
  ]
}}

Study material:
{context}

Questions:
{json.dumps(questions, ensure_ascii=False)}
"""
    raw = ask_ai(
        "You are a strict Accuracy Reviewer. Check facts against the supplied "
        "text. Rewrite unsupported questions. Never approve unsupported claims. "
        "Return valid JSON only.",
        prompt,
        json_mode=True
    )

    data = parse_json(raw)
    reviewed = []
    raw_items = data.get("questions", []) if isinstance(data, dict) else []

    for item in raw_items:
        normalized = normalize_question(item)
        if not normalized:
            continue

        supported_value = item.get("supported", False)
        supported = (
            supported_value is True
            or str(supported_value).strip().lower()
            in ["true", "yes", "1", "supported"]
        )

        normalized["supported"] = supported
        normalized["review_note"] = str(item.get("review_note", "")).strip()
        reviewed.append(normalized)

    return reviewed


def review_and_revise_quiz(generated, context, required_count):
    reviewed = accuracy_reviewer_agent(generated, context)
    approved = [q for q in reviewed if q.get("supported")]

    if len(approved) < required_count:
        missing = required_count - len(approved)
        replacement_prompt = f"""
Create exactly {missing} replacement MCQs using only the material below.
They must be factually supported by the material.
Return JSON only with a "questions" array. Each question needs question,
options A-D, answer A-D, and explanation.

Material:
{context}
"""
        replacement_raw = ask_ai(
            "You are a question-revision specialist. Replace unsupported or "
            "missing questions with new questions fully supported by the text. "
            "Return JSON only.",
            replacement_prompt,
            json_mode=True
        )
        replacements = extract_question_list(parse_json(replacement_raw))
        approved_texts = {q["question"].lower() for q in approved}

        for q in replacements:
            if q["question"].lower() not in approved_texts:
                q["supported"] = True
                q["review_note"] = (
                    "Replacement question generated from supplied material."
                )
                approved.append(q)
                approved_texts.add(q["question"].lower())
            if len(approved) >= required_count:
                break

    if len(approved) < required_count:
        raise ValueError(
            "The reviewer could not produce enough supported questions. "
            "Try 5 questions or use a longer, clearer PDF."
        )

    return approved[:required_count], reviewed


# =========================================================
# N8N WEBHOOK INTEGRATION
# =========================================================

def send_to_n8n(webhook_url, event, data):
    if not webhook_url.strip():
        return False, "Enter your n8n webhook URL in the sidebar."

    payload = {
        "event": event,
        "timestamp": datetime.now().isoformat(),
        "data": data
    }

    request = urllib.request.Request(
        webhook_url.strip(),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            response_body = response.read().decode("utf-8", errors="replace")
            return 200 <= response.status < 300, (
                f"n8n responded with HTTP {response.status}. {response_body[:300]}"
            )
    except Exception as error:
        return False, str(error)


# =========================================================
# A2A SPECIALIST CONNECTION
# =========================================================

def call_a2a_specialist(agent_url, message):
    payload = {
        "jsonrpc": "2.0",
        "id": "study-generator-request",
        "method": "message/send",
        "params": {
            "message": {
                "messageId": "study-question",
                "role": "user",
                "parts": [{"kind": "text", "text": message}]
            }
        }
    }

    request = urllib.request.Request(
        agent_url.strip(),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=90) as response:
        result = json.loads(response.read().decode("utf-8"))

    if result.get("error"):
        raise ValueError(str(result["error"]))

    return result.get("result", result)


# =========================================================
# STREAMLIT PAGE + PINK/BLACK DESIGN
# =========================================================

st.set_page_config(
    page_title="AI Study Material and Quiz Generator",
    page_icon="📚",
    layout="wide"
)

st.markdown("""
<style>
.stApp { background-color: #0e0e0e; color: white; }
h1, h2, h3 { color: #ff69b4 !important; }
p, label, span { color: #f5f5f5; }
.stButton > button, .stDownloadButton > button {
    background-color: #ff69b4; color: black; border: 0;
    border-radius: 10px; font-weight: 700;
}
.stButton > button:hover, .stDownloadButton > button:hover {
    background-color: #ff1493; color: white;
}
[data-testid="stMetric"] {
    background: #1c1c1c; border: 1px solid #ff69b4;
    padding: 16px; border-radius: 12px;
}
[data-testid="stExpander"] {
    background: #1c1c1c; border: 1px solid #ff69b4;
    border-radius: 10px;
}
</style>
""", unsafe_allow_html=True)


# =========================================================
# SESSION STATE
# =========================================================

defaults = {
    "ai_summary": None,
    "quiz_questions": None,
    "quiz_submitted": False,
    "quiz_answers": {},
    "quiz_attempt_saved": False,
    "quiz_difficulty": "Easy",
    "quiz_subject": "General",
    "quiz_pdf_name": "Study Material",
    "quiz_id": 0,
    "last_review": []
}
for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


# =========================================================
# HEADER + CONNECTION SETTINGS
# =========================================================

st.title("📚 AI-Powered Study Material and Quiz Generator")
st.write(
    "Upload PDFs, generate AI notes, create reviewed quizzes and track your learning."
)

st.sidebar.title("⚙️ Agent Connections")
n8n_url = st.sidebar.text_input(
    "n8n Webhook URL",
    value=DEFAULT_N8N_URL,
    help="Use the Production URL from your n8n Webhook node after activating the workflow."
)
a2a_url = st.sidebar.text_input(
    "A2A Specialist Agent URL",
    value=DEFAULT_A2A_URL,
    help="The local specialist service runs at http://localhost:8000/"
)
st.sidebar.caption(
    "n8n starts workflow events. The A2A service answers specialist questions."
)

st.divider()


# =========================================================
# PDF UPLOAD
# =========================================================

uploaded_file = st.file_uploader("Choose a PDF file", type=["pdf"])
st.header("📄 Upload Your Study Material")

if uploaded_file:
    try:
        reader = PdfReader(io.BytesIO(uploaded_file.getvalue()))
        extracted_text = "\n".join(
            page.extract_text() or "" for page in reader.pages
        ).strip()

        if not extracted_text:
            st.warning(
                "No selectable text was found. This may be a scanned PDF."
            )
            st.stop()

        st.success("PDF uploaded and text extracted successfully.")
        st.write("Total pages:", len(reader.pages))

        with st.expander("View extracted PDF text"):
            st.text_area("Extracted text", extracted_text, height=180)

        chunks = split_into_chunks(extracted_text)
        st.caption(
            f"Document divided into {len(chunks)} text chunks for RAG retrieval."
        )

        subject = st.text_input(
            "Enter subject name",
            placeholder="Example: Python, Biology, Mathematics",
            key="subject_input"
        )
        subject_name = subject.strip() or "General"

        # -------------------------------------------------
        # CONTENT ANALYST
        # -------------------------------------------------

        st.divider()
        st.header("🤖 AI Study Notes — Content Analyst Agent")

        if st.button("✨ Generate AI Study Notes"):
            try:
                with st.spinner(
                    "Content Analyst is retrieving and analysing your PDF..."
                ):
                    context = get_rag_context(
                        "main topics concepts definitions important points",
                        chunks
                    )
                    notes = content_analyst_agent(context)

                    output_id = save_generated_output(
                        subject_name, uploaded_file.name, "Study Notes", notes
                    )
                    st.session_state.ai_summary = notes

                    ok, message = send_to_n8n(
                        n8n_url,
                        "generation_completed",
                        {
                            "output_id": output_id,
                            "subject": subject_name,
                            "pdf_name": uploaded_file.name,
                            "output_type": "Study Notes",
                            "content": notes,
                            "approval_status": "Pending"
                        }
                    )

                st.success(
                    "Study notes generated and saved for teacher approval. "
                    f"Output ID: {output_id}"
                )
                if ok:
                    st.success("n8n received the generated-notes event.")
                else:
                    st.warning(
                        "Notes are saved in this app, but n8n did not receive "
                        "the event: " + message
                    )
            except Exception as error:
                st.error(f"Study-notes error: {error}")

        if st.session_state.ai_summary:
            st.subheader("📖 Your AI Study Notes")
            st.markdown(st.session_state.ai_summary)
            st.download_button(
                "📥 Download AI Notes as PDF",
                create_pdf("AI Generated Study Notes", st.session_state.ai_summary),
                file_name="AI_Study_Notes.pdf",
                mime="application/pdf"
            )

        # -------------------------------------------------
        # QUIZ CREATOR + ACCURACY REVIEWER
        # -------------------------------------------------

        st.divider()
        st.header("🧠 AI Quiz Generator")

        number_of_questions = st.selectbox(
            "Select number of questions", [5, 10, 15]
        )
        difficulty = st.selectbox(
            "Select quiz difficulty", ["Easy", "Medium", "Hard"]
        )

        if st.button("🎯 Generate and Review MCQ Quiz"):
            try:
                with st.spinner(
                    "Quiz Creator and Accuracy Reviewer are working..."
                ):
                    quiz_context = get_rag_context(
                        "definitions concepts facts examples processes relationships",
                        chunks
                    )
                    generated = generate_quiz_with_retries(
                        quiz_context, number_of_questions, difficulty
                    )
                    final_questions, reviewer_report = review_and_revise_quiz(
                        generated, quiz_context, number_of_questions
                    )

                    st.session_state.quiz_questions = final_questions
                    st.session_state.quiz_submitted = False
                    st.session_state.quiz_answers = {}
                    st.session_state.quiz_attempt_saved = False
                    st.session_state.quiz_difficulty = difficulty
                    st.session_state.quiz_subject = subject_name
                    st.session_state.quiz_pdf_name = uploaded_file.name
                    st.session_state.quiz_id += 1
                    st.session_state.last_review = reviewer_report

                    quiz_content = json.dumps(
                        final_questions, ensure_ascii=False, indent=2
                    )
                    output_id = save_generated_output(
                        subject_name, uploaded_file.name,
                        "Reviewed Quiz", quiz_content
                    )

                    ok, message = send_to_n8n(
                        n8n_url,
                        "generation_completed",
                        {
                            "output_id": output_id,
                            "subject": subject_name,
                            "pdf_name": uploaded_file.name,
                            "output_type": "Reviewed Quiz",
                            "content": quiz_content,
                            "approval_status": "Pending"
                        }
                    )

                st.success(
                    "Quiz generated, reviewed and saved for teacher approval. "
                    f"Output ID: {output_id}"
                )
                if ok:
                    st.success("n8n received the reviewed-quiz event.")
                else:
                    st.warning(
                        "Quiz is saved in this app, but n8n did not receive "
                        "the event: " + message
                    )

            except Exception as error:
                st.error(f"Quiz Generation Error: {error}")

        if st.session_state.last_review:
            with st.expander("🔍 Accuracy Reviewer Report"):
                for index, item in enumerate(
                    st.session_state.last_review, 1
                ):
                    st.write(
                        f"**Question {index}:** {item.get('question', '')}"
                    )
                    st.write(
                        "Supported:",
                        "Yes" if item.get("supported") else "No / revised"
                    )
                    st.caption(
                        item.get(
                            "review_note",
                            "Checked against the uploaded material."
                        )
                    )

        # -------------------------------------------------
        # INTERACTIVE QUIZ
        # -------------------------------------------------

        if st.session_state.quiz_questions:
            st.divider()
            st.subheader("📝 Attempt Your Quiz")
            questions = st.session_state.quiz_questions
            quiz_id = st.session_state.quiz_id

            with st.form(f"quiz_form_{quiz_id}"):
                for index, question in enumerate(questions):
                    st.markdown(
                        f"**Q{index + 1}. {question['question']}**"
                    )
                    st.radio(
                        "Choose your answer:",
                        ["A", "B", "C", "D"],
                        format_func=lambda choice, opts=question["options"]: (
                            f"{choice}. {opts[choice]}"
                        ),
                        key=f"answer_{quiz_id}_{index}",
                        index=None
                    )
                submitted = st.form_submit_button(
                    "✅ Submit Quiz", use_container_width=True
                )

            if submitted:
                st.session_state.quiz_submitted = True
                st.session_state.quiz_answers = {
                    index: st.session_state.get(
                        f"answer_{quiz_id}_{index}"
                    )
                    for index in range(len(questions))
                }

            if st.session_state.quiz_submitted:
                score = sum(
                    1 for index, question in enumerate(questions)
                    if st.session_state.quiz_answers.get(index)
                    == question["answer"]
                )
                percentage = score / len(questions) * 100

                st.divider()
                st.header("🏆 Quiz Results")
                st.metric("Your Score", f"{score}/{len(questions)}")
                st.progress(int(percentage))
                st.write(f"**Percentage: {percentage:.1f}%**")

                if percentage >= 80:
                    st.success("Excellent work! 🎉")
                elif percentage >= 50:
                    st.info("Good effort! Keep practising. 💪")
                else:
                    st.warning("Keep studying. You can improve! 📚")

                if not st.session_state.quiz_attempt_saved:
                    save_quiz_attempt(
                        st.session_state.quiz_pdf_name,
                        st.session_state.quiz_subject,
                        st.session_state.quiz_difficulty,
                        len(questions), score, percentage
                    )
                    st.session_state.quiz_attempt_saved = True
                    st.success("Your attempt was saved to Quiz History.")

                st.subheader("📋 Answer Review")
                report = (
                    f"Study Material: {st.session_state.quiz_pdf_name}\n"
                    f"Subject: {st.session_state.quiz_subject}\n"
                    f"Difficulty: {st.session_state.quiz_difficulty}\n"
                    f"Score: {score}/{len(questions)}\n"
                    f"Percentage: {percentage:.1f}%\n\n"
                )

                for index, question in enumerate(questions):
                    user_answer = st.session_state.quiz_answers.get(index)
                    st.markdown(
                        f"**Q{index + 1}. {question['question']}**"
                    )
                    if user_answer == question["answer"]:
                        st.success(
                            f"Correct! Your answer: {user_answer}"
                        )
                    else:
                        st.error(
                            f"Your answer: {user_answer or 'Not answered'} | "
                            f"Correct answer: {question['answer']}"
                        )
                    st.write(
                        "Explanation: " + question.get("explanation", "")
                    )
                    report += (
                        f"Q{index + 1}: {question['question']}\n"
                        f"Your answer: {user_answer or 'Not answered'}\n"
                        f"Correct answer: {question['answer']}\n"
                        f"Explanation: {question.get('explanation', '')}\n\n"
                    )

                st.download_button(
                    "📥 Download Quiz Results as PDF",
                    create_pdf("AI Quiz Results", report),
                    file_name="Quiz_Results.pdf",
                    mime="application/pdf",
                    key=f"quiz_result_pdf_{quiz_id}"
                )

        # -------------------------------------------------
        # A2A SPECIALIST AGENT
        # -------------------------------------------------

        st.divider()
        st.header("🤝 A2A Specialist Agent")
        st.write(
            "Ask the connected specialist agent to explain a topic from this PDF."
        )

        specialist_question = st.text_input(
            "Ask the specialist agent",
            placeholder="Example: Explain the most difficult concept in this PDF."
        )

        if st.button("Connect to Specialist Agent"):
            if not specialist_question.strip():
                st.warning("Enter a question first.")
            else:
                try:
                    with st.spinner("Contacting the specialist agent..."):
                        relevant_text = get_rag_context(
                            specialist_question, chunks
                        )
                        response = call_a2a_specialist(
                            a2a_url,
                            specialist_question
                            + "\n\nRelevant course material:\n"
                            + relevant_text
                        )

                    st.success("Specialist agent responded.")

                    message = (
                        response.get("result", response)
                        if isinstance(response, dict)
                        else response
                    )

                    # A2A agents may return a message object with text parts,
                    # or a JSON-RPC result containing an artifact.
                    answer_parts = []

                    if isinstance(message, dict):
                        parts = message.get("parts", [])

                        for part in parts:
                            if isinstance(part, dict) and part.get("kind") == "text":
                                answer_parts.append(part.get("text", ""))

                        if not answer_parts and isinstance(message.get("artifacts"), list):
                            for artifact in message["artifacts"]:
                                for part in artifact.get("parts", []):
                                    if (
                                        isinstance(part, dict)
                                        and part.get("kind") == "text"
                                    ):
                                        answer_parts.append(part.get("text", ""))

                    answer = "\n\n".join(
                        text for text in answer_parts if text
                    )

                    if answer:
                        st.markdown(answer)
                    elif isinstance(message, str):
                        st.markdown(message)
                    else:
                        st.error(
                            "The specialist responded, but no readable text "
                            "was found in its response."
                        )

                except Exception as error:
                    st.error(
                        "Could not contact the A2A specialist. Make sure "
                        "specialist_agent.py is running. Details: " + str(error)
                    )

    except Exception as error:
        st.error(f"PDF processing error: {error}")

else:
    st.info("Upload a PDF to get started.")


# =========================================================
# TEACHER APPROVAL
# =========================================================

st.divider()
st.header("👩‍🏫 Teacher Approval")
st.write(
    "Generated notes and quizzes remain Pending until a teacher approves them."
)

outputs = load_outputs()
if not outputs:
    st.info("No generated outputs are waiting for approval yet.")
else:
    for output in outputs:
        with st.expander(
            f"Output #{output['output_id']} | {output['output_type']} | "
            f"{output['approval_status']}"
        ):
            st.write("**Subject:**", output["subject"])
            st.write("**PDF:**", output["pdf_name"])
            st.write("**Created:**", output["created_at"])
            st.write("**Status:**", output["approval_status"])

            if output["approval_status"] == "Pending":
                st.text_area(
                    "Generated content",
                    output["content"],
                    height=160,
                    key=f"approval_content_{output['output_id']}"
                )
                approve_col, reject_col = st.columns(2)

                with approve_col:
                    if st.button(
                        "✅ Teacher Approves",
                        key=f"approve_{output['output_id']}"
                    ):
                        update_approval(output["output_id"], "Approved")
                        ok, message = send_to_n8n(
                            n8n_url,
                            "output_approved",
                            {
                                "output_id": output["output_id"],
                                "subject": output["subject"],
                                "pdf_name": output["pdf_name"],
                                "output_type": output["output_type"],
                                "content": output["content"],
                                "approval_status": "Approved"
                            }
                        )
                        st.success(
                            "Output approved and finalized in the app."
                        )
                        if ok:
                            st.success("n8n received the approval event.")
                        else:
                            st.warning(
                                "Approval is saved locally, but n8n "
                                "notification failed: " + message
                            )
                        st.rerun()

                with reject_col:
                    if st.button(
                        "❌ Reject Output",
                        key=f"reject_{output['output_id']}"
                    ):
                        update_approval(output["output_id"], "Rejected")
                        st.warning("Output rejected.")
                        st.rerun()

            elif output["approval_status"] == "Approved":
                st.success(
                    "Approved and finalized on: " + str(output["approved_at"])
                )
                st.download_button(
                    "📥 Download Approved Output",
                    output["content"],
                    file_name=f"approved_output_{output['output_id']}.txt",
                    key=f"approved_download_{output['output_id']}"
                )
            else:
                st.error("This output was rejected.")


# =========================================================
# QUIZ HISTORY
# =========================================================

st.divider()
st.header("📚 Quiz History")
history = load_history()

if not history:
    st.info("Complete a quiz to see your history here.")
else:
    for attempt in history:
        with st.expander(
            f"{attempt['pdf_name']} | {attempt['percentage']:.1f}% | "
            f"{attempt['attempted_at']}"
        ):
            st.write("**Subject:**", attempt.get("subject") or "General")
            st.write("**Difficulty:**", attempt["difficulty"])
            st.write(
                "**Score:**",
                f"{attempt['correct_answers']}/{attempt['total_questions']}"
            )
            st.write("**Percentage:**", f"{attempt['percentage']:.1f}%")
            st.write("**Attempted on:**", attempt["attempted_at"])


# =========================================================
# PERFORMANCE DASHBOARD
# =========================================================

st.divider()
st.header("📊 Performance Dashboard")

if not history:
    st.info("Your performance dashboard will appear after your first quiz.")
else:
    total_quizzes = len(history)
    scores = [item["percentage"] for item in history]

    c1, c2, c3 = st.columns(3)
    c1.metric("Total Quizzes", total_quizzes)
    c2.metric("Average Score", f"{sum(scores) / total_quizzes:.1f}%")
    c3.metric("Highest Score", f"{max(scores):.1f}%")

    st.subheader("🎯 Performance by Difficulty")
    difficulty_scores = {}
    for attempt in history:
        difficulty_scores.setdefault(
            attempt["difficulty"], []
        ).append(attempt["percentage"])

    for name, values in difficulty_scores.items():
        average = sum(values) / len(values)
        st.write(f"**{name}:** {average:.1f}% average")
        st.progress(int(average))

    st.subheader("📚 Performance by Subject")
    subject_scores = {}
    for attempt in history:
        name = attempt.get("subject") or "General"
        subject_scores.setdefault(name, []).append(attempt["percentage"])

    for name, values in subject_scores.items():
        average = sum(values) / len(values)
        st.write(f"**{name}:** {average:.1f}% average")
        st.progress(int(average))

    st.subheader("🕒 Recent Quiz Attempts")
    for attempt in history[:5]:
        st.write(
            f"**{attempt['pdf_name']}** — "
            f"{attempt['correct_answers']}/{attempt['total_questions']} "
            f"({attempt['percentage']:.1f}%)"
        )
        st.caption(
            f"{attempt.get('subject') or 'General'} | "
            f"{attempt['difficulty']} | {attempt['attempted_at']}"
        )
        st.divider()
