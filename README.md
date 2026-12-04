# 🕷️ SPIDEY API

A FastAPI-powered multi-model AI gateway with custom API key management, SHA-256 key hashing, rate limiting, conversation memory, multimodal support (image & audio), and a built-in Admin Dashboard.

---

## ✨ Features

- **Multi-Model Routing:** Supports Google Gemini (`spidey-fast`, `spidey-pro`) and local Ollama models (`spidey-local`, `spidey-coder`).
- **Custom API Keys:** Generate, list, and revoke user API keys (`ai_sk_...`) stored securely as SHA-256 hashes in SQLite.
- **Usage Quotas & Rate Limiting:** Tracks per-key request limits, token usage, and enforces a 10 requests/minute rate limit.
- **Conversation Memory:** Persistent session-based chat history stored in SQLite.
- **Streaming & Tools:** Server-Sent Events (SSE) streaming (`/ask/stream`) and built-in AI tools (time & calculator).
- **Multimodal Support:** Analyze images (`/ask-image`) and transcribe/query audio (`/ask-audio`).
- **Admin Dashboard:** Manage keys, view live usage bars, and revoke keys directly from `admin.html`.

---

## 🛠️ Tech Stack

- **Backend:** Python, FastAPI, Uvicorn
- **AI Providers:** Google GenAI (`google-genai`), Ollama (`httpx`)
- **Database:** SQLite (`api_keys.db`)
- **Frontend:** HTML, CSS, Vanilla JavaScript (`admin.html`)

---

## 🚀 Quick Start

### 1. Clone the repository
```bash
git clone https://github.com/srikanthn112/srikanthn112.git
cd srikanthn112
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure environment variables
Create a `.env` file in the root folder:
```env
GEMINI_API_KEY=your_google_ai_studio_key_here
ADMIN_API_KEY=your_chosen_admin_secret
```

### 4. Run the server
```bash
uvicorn main:app --reload
```

- **Swagger UI:** `[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)`
- **Admin Dashboard:** Open `admin.html` in your browser and enter your `ADMIN_API_KEY`.

---

## 📡 API Endpoints

| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/` | Public | Health check |
| `GET` | `/models` | Public | List available AI models |
| `POST` | `/keys/create` | Admin | Generate a new user API key |
| `GET` | `/keys` | Admin | View all keys, usage, and token counts |
| `POST` | `/keys/revoke` | Admin | Revoke an existing API key |
| `POST` | `/ask` | API Key | Send a prompt with conversation memory |
| `POST` | `/ask/stream` | API Key | Stream AI responses live (SSE) |
| `POST` | `/ask-image` | API Key | Analyze an uploaded image |
| `POST` | `/ask-audio` | API Key | Transcribe or ask questions about audio |
| `GET` | `/history/{session_id}` | API Key | View chat history for a session |
| `DELETE` | `/history/{session_id}` | API Key | Clear chat history for a session |
