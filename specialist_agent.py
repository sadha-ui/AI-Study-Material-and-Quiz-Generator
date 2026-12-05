from fastapi import FastAPI
from pydantic import BaseModel
import ollama

app = FastAPI(title="Study Generator A2A Specialist Agent")

MODEL = "llama3.2:3b"


class Part(BaseModel):
    kind: str = "text"
    text: str = ""


class Message(BaseModel):
    messageId: str = "request-1"
    role: str = "user"
    parts: list[Part] = []


class Params(BaseModel):
    message: Message


class JsonRpcRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = "1"
    method: str
    params: Params | dict = {}


@app.get("/health")
def health():
    return {"status": "ok", "service": "Study Generator A2A Specialist"}


@app.get("/.well-known/agent.json")
def agent_card():
    return {
        "name": "Study Material Specialist",
        "description": "Explains concepts using supplied course material.",
        "url": "http://localhost:8000/",
        "version": "1.0.0",
        "capabilities": {"streaming": False},
        "skills": [
            {
                "id": "explain-course-content",
                "name": "Explain course content",
                "description": "Answers questions using relevant supplied study material."
            }
        ]
    }


@app.post("/")
def handle_a2a(request: JsonRpcRequest):
    if request.method != "message/send":
        return {
            "jsonrpc": "2.0",
            "id": request.id,
            "error": {"code": -32601, "message": "Method not found"}
        }

    params = request.params
    if isinstance(params, dict):
        message = params.get("message", {})
    else:
        message = params.message.model_dump()

    parts = message.get("parts", [])
    user_text = "\n".join(
        part.get("text", "")
        for part in parts
        if part.get("kind", "text") == "text"
    ).strip()

    if not user_text:
        answer = "Please provide a question and relevant study material."
    else:
        response = ollama.chat(
            model=MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a specialist study assistant. Explain concepts "
                        "clearly in beginner-friendly language. Prioritize the "
                        "course material included in the user's message. If the "
                        "material does not contain the answer, say that clearly."
                    )
                },
                {"role": "user", "content": user_text}
            ],
            options={"temperature": 0.2}
        )
        answer = response["message"]["content"]

    return {
        "jsonrpc": "2.0",
        "id": request.id,
        "result": {
            "kind": "message",
            "messageId": "specialist-response-1",
            "role": "agent",
            "parts": [{"kind": "text", "text": answer}]
        }
    }
