# Bilingual AI Service Desk Agent (English & Arabic)

Production-oriented bilingual IT Service Desk chatbot supporting **English**, **Arabic** (Modern Standard Arabic & conversational dialects), and **mixed-language** troubleshooting with RAG over a persistent ChromaDB knowledge base and automated ticket creation (simulated locally, ManageEngine ServiceDesk Plus-ready).

## Architecture Overview

- **Language & Issue Understanding (`agents/`)**: Automatic English/Arabic/Mixed detection, dialect & typo tolerance, intent classification, ambiguity detection, and topic-switch handling.
- **Multilingual RAG (`rag/`)**: Document ingestion (PDF, DOCX, TXT, MD, HTML, approved URLs), section-aware ~500-token chunking with 100-token overlap, SHA-256 incremental indexing, persistent ChromaDB + BM25 hybrid retrieval, technical reranking, access-group filtering, and structured pre-generation solution validation.
- **Tools & Ticketing (`tools/`, `services/`, `api_clients/`)**:
  - `search_knowledge_base`: Hybrid retrieval + reranking with permission enforcement.
  - `create_support_ticket`: Validated, idempotent ticket creation with duplicate prevention (`MockTicketClient` for local MVP; `ManageEngineClient` for Cloud & On-Premises).
- **Conversation State (`database/`, `services/conversation_service.py`)**: Per-user, per-conversation state isolation (SQLite locally; PostgreSQL-ready).

## Setup & Installation

```powershell
cd "c:\Service desk\service_desk_agent"
uv venv .venv --python 3.12
.\.venv\Scripts\activate
uv pip install -r requirements.txt
```

## Environment Configuration

Copy `.env.example` to `.env` and configure values as needed:

```powershell
Copy-Item .env.example .env
```

- By default, `USE_LOCAL_EMBEDDINGS=true` uses `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` and `MOCK_TICKETING_ENABLED=true` uses simulated ManageEngine tickets (`SIM-SD-*`), allowing full local execution without external credentials.
- To enable Azure OpenAI LLM reasoning & embeddings, set `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_CHAT_DEPLOYMENT`, and `AZURE_OPENAI_EMBEDDING_DEPLOYMENT`.

## Document Ingestion

Ingest the sample English and Arabic knowledge base documents into persistent ChromaDB:

```powershell
.\.venv\Scripts\python.exe scripts/ingest_documents.py
```

Options:
- `--kb-dir <path>`: Custom knowledge base directory (default: `./knowledge_base`).
- `--force`: Re-embed all documents regardless of content hash.
- `--no-sync-deletions`: Keep removed documents in ChromaDB.

## Running the Chatbot

### Terminal Chat Interface (Local MVP)

```powershell
.\.venv\Scripts\python.exe cli.py
```

Commands inside the CLI:
- `/new` — Start a fresh conversation.
- `/exit` — Exit the terminal chat.

### FastAPI Server

```powershell
.\.venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8000 --reload
```

Endpoints:
- `GET /health`
- `POST /chat`

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests -v
```
