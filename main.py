import os
import json
import time
import secrets
from datetime import datetime
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Depends, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from google import genai
from google.genai import types
import httpx
import database

# Load GEMINI_API_KEY and ADMIN_API_KEY from .env
load_dotenv()

app = FastAPI(title="SPIDEY API")
database.init_db()

# Allow requests from your local index.html chat UI
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "change-this-admin-secret")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"

ai_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# --- SPIDEY MODEL REGISTRY ---
MODELS = {
    "spidey-fast":  {"provider": "gemini", "model_id": "gemini-2.5-flash", "description": "Fast cloud model for everyday tasks"},
    "spidey-pro":   {"provider": "gemini", "model_id": "gemini-2.5-pro",   "description": "Smarter cloud model for complex reasoning & coding"},
    "spidey-local": {"provider": "ollama", "model_id": "llama3.2",         "description": "Free local model running via Ollama"},
    "spidey-coder": {"provider": "ollama", "model_id": "qwen2.5-coder",    "description": "Local coding model (run: ollama pull qwen2.5-coder)"},
}

# --- RATE LIMITING (10 requests per 60 seconds per key) ---
RATE_LIMIT_RPM = 10
request_timestamps: dict[int, list[float]] = {}


class PromptRequest(BaseModel):
    prompt: str
    model: str = "spidey-fast"
    session_id: str = "default"
    system_prompt: Optional[str] = None
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)


# --- SPIDEY AI TOOLS ---
def get_current_time() -> str:
    """Returns the current local date and time."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def calculate(operation: str, a: float, b: float) -> str:
    """Performs basic math. operation must be 'add', 'subtract', 'multiply', or 'divide'."""
    if operation == "add":
        return str(a + b)
    elif operation == "subtract":
        return str(a - b)
    elif operation == "multiply":
        return str(a * b)
    elif operation == "divide":
        return "Error: Division by zero" if b == 0 else str(a / b)
    return "Error: Unknown operation"


SPIDEY_TOOLS = [get_current_time, calculate]


# --- AUTH & RATE LIMIT DEPENDENCIES ---
def require_admin(x_admin_key: str = Header(...)):
    if not secrets.compare_digest(x_admin_key, ADMIN_API_KEY):
        raise HTTPException(status_code=403, detail="Forbidden: Invalid admin key")


def require_api_key(x_api_key: str = Header(...)):
    result = database.verify_key(x_api_key)
    if not result:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key")
    if result["status"] == "limit_exceeded":
        raise HTTPException(
            status_code=429,
            detail=f"Usage limit reached ({result['max_requests']} requests max)."
        )

    # Enforce per-minute rate limit
    now = time.time()
    key_id = result["id"]
    recent = [t for t in request_timestamps.get(key_id, []) if now - t < 60]
    if len(recent) >= RATE_LIMIT_RPM:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded: max {RATE_LIMIT_RPM} requests per minute."
        )
    recent.append(now)
    request_timestamps[key_id] = recent

    return result


# --- GENERAL & MODEL ROUTES ---
@app.get("/")
def home():
    return {"message": "SPIDEY API is running! Go to /docs to test it."}


@app.get("/models")
def list_models():
    return {
        "available_models": [
            {"id": name, "provider": info["provider"], "description": info["description"]}
            for name, info in MODELS.items()
        ]
    }


# --- ADMIN KEY MANAGEMENT ROUTES ---
@app.post("/keys/create", dependencies=[Depends(require_admin)])
def generate_key(owner: str, max_requests: int = 100):
    new_key = database.create_key(owner, max_requests)
    return {
        "owner": owner,
        "api_key": new_key,
        "key_prefix": new_key[:12],
        "max_requests": max_requests,
        "warning": "Save this key now. It cannot be viewed again."
    }


@app.get("/keys", dependencies=[Depends(require_admin)])
def get_all_keys():
    return {"keys": database.list_keys()}


@app.post("/keys/revoke", dependencies=[Depends(require_admin)])
def revoke_api_key(key_prefix: str):
    if not database.revoke_key(key_prefix):
        raise HTTPException(status_code=404, detail="No API key found with that prefix.")
    return {"message": f"API key '{key_prefix}...' has been revoked."}


# --- CONVERSATION MEMORY ROUTES ---
@app.get("/history/{session_id}")
def view_session(session_id: str, user: dict = Depends(require_api_key)):
    history = database.get_history(session_id, user["owner"])
    return {"session_id": session_id, "messages": history}


@app.delete("/history/{session_id}")
def reset_session(session_id: str, user: dict = Depends(require_api_key)):
    database.clear_history(session_id, user["owner"])
    return {"message": f"Cleared history for session '{session_id}'."}


# --- AI CHAT ROUTES ---
@app.post("/ask")
async def ask_ai(body: PromptRequest, user: dict = Depends(require_api_key)):
    owner = user["owner"]
    model_key = body.model.lower()

    if model_key not in MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown model '{body.model}'. Available: {list(MODELS.keys())}"
        )

    selected = MODELS[model_key]
    provider = selected["provider"]
    model_id = selected["model_id"]

    history = database.get_history(body.session_id, owner)
    messages = history + [{"role": "user", "content": body.prompt}]
    tokens_used = 0

    if provider == "gemini":
        if not ai_client:
            raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not set.")
        try:
            gemini_contents = [
                {
                    "role": "model" if msg["role"] == "assistant" else "user",
                    "parts": [{"text": msg["content"]}]
                }
                for msg in messages
            ]
            response = ai_client.models.generate_content(
                model=model_id,
                contents=gemini_contents,
                config=types.GenerateContentConfig(
                    tools=SPIDEY_TOOLS,
                    system_instruction=body.system_prompt,
                    temperature=body.temperature,
                )
            )
            ai_reply = response.text
            if response.usage_metadata and response.usage_metadata.total_token_count:
                tokens_used = response.usage_metadata.total_token_count
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Gemini error: {str(e)}")

    elif provider == "ollama":
        ollama_messages = messages
        if body.system_prompt:
            ollama_messages = [{"role": "system", "content": body.system_prompt}] + messages
        payload = {
            "model": model_id,
            "messages": ollama_messages,
            "options": {"temperature": body.temperature},
            "stream": False
        }
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                res = await client.post(OLLAMA_CHAT_URL, json=payload)
                res.raise_for_status()
                data = res.json()
                ai_reply = data.get("message", {}).get("content", "")
                tokens_used = data.get("prompt_eval_count", 0) + data.get("eval_count", 0)
        except httpx.ConnectError:
            raise HTTPException(
                status_code=503,
                detail="Cannot connect to Ollama. Make sure Ollama is running locally."
            )

    database.save_message(body.session_id, owner, "user", body.prompt)
    database.save_message(body.session_id, owner, "assistant", ai_reply)
    database.add_tokens(user["id"], tokens_used)

    return {
        "user": owner,
        "session_id": body.session_id,
        "model": model_key,
        "tokens_used": tokens_used,
        "response": ai_reply
    }


@app.post("/ask/stream")
async def ask_ai_stream(body: PromptRequest, user: dict = Depends(require_api_key)):
    owner = user["owner"]
    model_key = body.model.lower()

    if model_key not in MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown model '{body.model}'. Available: {list(MODELS.keys())}"
        )

    selected = MODELS[model_key]
    provider = selected["provider"]
    model_id = selected["model_id"]

    if provider == "gemini" and not ai_client:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not set.")

    history = database.get_history(body.session_id, owner)
    messages = history + [{"role": "user", "content": body.prompt}]

    async def event_generator():
        full_reply = ""
        tokens_used = 0
        try:
            if provider == "gemini":
                gemini_contents = [
                    {
                        "role": "model" if msg["role"] == "assistant" else "user",
                        "parts": [{"text": msg["content"]}]
                    }
                    for msg in messages
                ]
                response_stream = ai_client.models.generate_content_stream(
                    model=model_id,
                    contents=gemini_contents,
                    config=types.GenerateContentConfig(
                        tools=SPIDEY_TOOLS,
                        system_instruction=body.system_prompt,
                        temperature=body.temperature,
                    )
                )
                for chunk in response_stream:
                    if chunk.text:
                        full_reply += chunk.text
                        yield f"data: {json.dumps({'chunk': chunk.text})}\n\n"
                    if getattr(chunk, "usage_metadata", None) and chunk.usage_metadata.total_token_count:
                        tokens_used = chunk.usage_metadata.total_token_count

            elif provider == "ollama":
                ollama_messages = messages
                if body.system_prompt:
                    ollama_messages = [{"role": "system", "content": body.system_prompt}] + messages
                payload = {
                    "model": model_id,
                    "messages": ollama_messages,
                    "options": {"temperature": body.temperature},
                    "stream": True
                }
                async with httpx.AsyncClient(timeout=60.0) as client:
                    async with client.stream("POST", OLLAMA_CHAT_URL, json=payload) as res:
                        res.raise_for_status()
                        async for line in res.aiter_lines():
                            if line:
                                data = json.loads(line)
                                text = data.get("message", {}).get("content", "")
                                if text:
                                    full_reply += text
                                    yield f"data: {json.dumps({'chunk': text})}\n\n"
                                if data.get("done"):
                                    tokens_used = data.get("prompt_eval_count", 0) + data.get("eval_count", 0)

            if full_reply:
                database.save_message(body.session_id, owner, "user", body.prompt)
                database.save_message(body.session_id, owner, "assistant", full_reply)
                database.add_tokens(user["id"], tokens_used)

            yield "data: [DONE]\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# --- MULTIMODAL ROUTES (IMAGE & AUDIO) ---
@app.post("/ask-image")
async def ask_with_image(
    file: UploadFile = File(...),
    prompt: str = Form("Describe this image in detail."),
    user: dict = Depends(require_api_key)
):
    if not ai_client:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not set.")

    if file.content_type not in ["image/jpeg", "image/png", "image/webp"]:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Upload a JPG, PNG, or WEBP image."
        )

    try:
        image_bytes = await file.read()
        image_part = types.Part.from_bytes(
            data=image_bytes,
            mime_type=file.content_type
        )
        response = ai_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[image_part, prompt]
        )
        tokens_used = 0
        if response.usage_metadata and response.usage_metadata.total_token_count:
            tokens_used = response.usage_metadata.total_token_count
            database.add_tokens(user["id"], tokens_used)

        return {
            "user": user["owner"],
            "filename": file.filename,
            "model": "spidey-gemini-vision",
            "tokens_used": tokens_used,
            "response": response.text
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Image analysis failed: {str(e)}")


@app.post("/ask-audio")
async def ask_with_audio(
    file: UploadFile = File(...),
    prompt: str = Form("Transcribe this audio and respond to any questions in it."),
    user: dict = Depends(require_api_key)
):
    if not ai_client:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not set.")

    allowed_audio_types = [
        "audio/mpeg",
        "audio/wav",
        "audio/x-wav",
        "audio/ogg",
        "audio/mp4",
        "audio/aac",
        "audio/flac",
        "audio/webm"
    ]

    if file.content_type not in allowed_audio_types:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio type: {file.content_type}. Upload MP3, WAV, OGG, M4A, AAC, FLAC, or WEBM."
        )

    try:
        audio_bytes = await file.read()
        audio_part = types.Part.from_bytes(
            data=audio_bytes,
            mime_type=file.content_type
        )
        response = ai_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[audio_part, prompt]
        )
        tokens_used = 0
        if response.usage_metadata and response.usage_metadata.total_token_count:
            tokens_used = response.usage_metadata.total_token_count
            database.add_tokens(user["id"], tokens_used)

        return {
            "user": user["owner"],
            "filename": file.filename,
            "model": "spidey-gemini-audio",
            "tokens_used": tokens_used,
            "response": response.text
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Audio processing failed: {str(e)}")