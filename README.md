# 📚 AI Study Material and Quiz Generator

An AI-powered study assistant that transforms uploaded study materials into easy-to-understand notes and interactive quizzes using multi-agent AI, Retrieval-Augmented Generation (RAG), and A2A communication.

## 🚀 Project Overview

The AI Study Material and Quiz Generator helps students study more efficiently by analysing uploaded PDF documents, generating structured study notes, creating quizzes, and evaluating answers.

The system uses three main AI agents:

- **Content Analyst:** Analyses uploaded study material and extracts important concepts.
- **Quiz Creator:** Generates questions based on the uploaded content.
- **Accuracy Reviewer:** Reviews generated questions for quality and relevance.

A specialist agent is also accessed through an A2A service.

## ✨ Key Features

- PDF document upload and text extraction
- AI-generated study notes
- Interactive quiz generation
- Customizable question count and difficulty
- Answer evaluation with scores and feedback
- RAG-based retrieval from uploaded documents
- Multi-agent processing
- A2A specialist agent integration
- SQLite-based quiz history
- Performance dashboard to track quiz scores
- PDF export of generated study notes
- n8n workflow automation

## 🧠 System Architecture

1. Students upload course materials through the Streamlit interface.
2. PDF text is extracted and processed.
3. Relevant content is retrieved using RAG.
4. The Content Analyst analyses the material.
5. The Quiz Creator generates questions.
6. The Accuracy Reviewer reviews the generated questions.
7. The specialist agent is accessed through A2A communication.
8. Results are displayed in the Streamlit application.
9. Quiz attempts and scores are stored using SQLite.

## 🛠️ Technologies Used

| Technology | Purpose |
|---|---|
| Python | Core programming language |
| Streamlit | User interface and dashboard |
| Ollama (Llama 3.2:3B) | Local language model |
| RAG | Relevant content retrieval |
| SQLite | Quiz history and score storage |
| n8n | Workflow automation |
| A2A | Specialist agent communication |
| PyPDF | PDF text extraction |
| ReportLab | PDF generation |

## 🌐 Project Links & Access

| Resource | Link |
|---|---|
| GitHub Repository | https://github.com/sadha-ui/AI-Study-Material-and-Quiz-Generator |
| Streamlit Web Application (local) | http://localhost:8501 |
| n8n Dashboard (local) | http://localhost:5678 |
| n8n Workflow Webhook (local) | http://localhost:5678/webhook/study-generator |
| A2A Specialist Agent (local) | http://localhost:8000/ |

**Note:** The Streamlit application, n8n dashboard, webhook, and A2A service are locally hosted and require the respective services to be running.

## 📁 Project Structure

```text
AI-Study-Material-and-Quiz-Generator/
│
├── app/
│   ├── app.py
│   └── specialist_agent.py
│
├── n8n/
│   └── ai_study_generator_workflow.json
│
├── screenshots/
│   ├── dashboard.png.png
│   └── quiz_genrator.png.png
│
├── README.md
├── requirements.txt
└── .gitignore
```

## ⚙️ Installation and Setup

### 1. Clone the repository

```bash
git clone https://github.com/sadha-ui/AI-Study-Material-and-Quiz-Generator.git
```

### 2. Navigate to the project directory

```bash
cd AI-Study-Material-and-Quiz-Generator
```

### 3. Create and activate a virtual environment

```bash
python -m venv .venv
```

For Windows Git Bash:

```bash
source .venv/Scripts/activate
```

### 4. Install dependencies

```bash
python -m pip install -r requirements.txt
```

### 5. Start Ollama and download the model

```bash
ollama pull llama3.2:3b
```

Make sure the Ollama service is running.

### 6. Run the Streamlit application

```bash
python -m streamlit run app/app.py
```

### 7. Run the A2A specialist agent

Open another terminal from the project root:

```bash
python -m uvicorn app.specialist_agent:app --host 0.0.0.0 --port 8000
```

Start n8n separately and activate the configured workflow.

## 📸 Application Screenshots

### Dashboard

![Dashboard](screenshots/dashboard.png.png)

### Quiz Generator

![Quiz Generator](screenshots/quiz_genrator.png.png)

## 🎯 Project Objective

The objective of this project is to simplify the learning process by combining AI-based content analysis, automated quiz generation, document retrieval, and performance tracking into a single application.

**Developed using Python, Streamlit, RAG, Multi-Agent AI, n8n, and A2A integration.**
