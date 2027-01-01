from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse, FileResponse
from pydantic import BaseModel
from typing import Optional
import base64
import os
import io
from pathlib import Path
import PyPDF2
from PIL import Image

# Initialize Database correctly from backend directory
from .database.db_manager import (
    init_db, create_session, save_message, get_chat_history,
    get_all_sessions, delete_session, update_session_context,
    get_session_context
)
from .utils.ai_assistant import AIServiceUnavailable, stream_chat_response
from .config.settings import GROQ_API_KEY
from .demo_access import demo_access

app = FastAPI(title="ScanSense AI API")

# The frontend is served from the same origin. No wildcard CORS or anonymous
# medical-data endpoints. This demo is explicitly single-owner, not a
# production clinical application.
app.middleware("http")(demo_access)

@app.get("/healthz")
def healthz():
    return {"status": "ok"}

@app.on_event("startup")
def startup_event():
    try:
        # Make sure we're initializing the SQLite tables
        init_db()
        print("✅ Database initialized successfully")
    except Exception as e:
        print(f"❌ Database initialization error: {str(e)}")
        raise

# Models
class ChatRequest(BaseModel):
    session_id: Optional[int] = None
    message: str
    context: Optional[str] = None
    content_type: Optional[str] = None

class SessionCreate(BaseModel):
    title: Optional[str] = None

@app.post("/api/sessions")  # Create new chat session
def new_session(session: SessionCreate):
    session_id = create_session(session.title)
    return {"session_id": session_id}

@app.get("/api/sessions")   # List all chat sessions
def list_sessions():
    return {"sessions": get_all_sessions()}

@app.get("/api/sessions/{session_id}/history")  # Get chat history for a session 
def get_history(session_id: int):
    return {"history": get_chat_history(session_id)}

@app.delete("/api/sessions/{session_id}")   # Delete a chat session
def delete_chat_session(session_id: int):
    delete_session(session_id)
    return {"status": "deleted"}

@app.post("/api/upload")    # Upload a image or PDF/Word/Image file and extract content
async def upload_file(file: UploadFile = File(...)):
    """ Endpoint to extract content from files and return context """
    try:
        content = await file.read(10 * 1024 * 1024 + 1)
        if len(content) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Demo file is larger than 10 MB")
        file_ext = os.path.splitext(file.filename or "")[1].lower()
        
        extracted_context = ""
        content_type = ""
        encoded_image = None
        
        if file_ext == '.pdf':
            content_type = 'pdf'
            pdf_reader = PyPDF2.PdfReader(io.BytesIO(content))
            for page in pdf_reader.pages[:50]:
                extracted_context += page.extract_text() or ""
                
        elif file_ext == '.docx':
            content_type = 'pdf'  # Treat document text context same as pdf
            import docx
            doc = docx.Document(io.BytesIO(content))
            text_runs = []
            for p in doc.paragraphs:
                if p.text.strip():
                    text_runs.append(p.text)
            for table in doc.tables:
                for row in table.rows:
                    row_text = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                    if row_text:
                        text_runs.append(" | ".join(row_text))
            extracted_context = "\n".join(text_runs)
            
        elif file_ext == '.doc':
            content_type = 'pdf'  # Treat document text context same as pdf
            import re
            # Extract plain text sequences from old binary .doc files as a fallback
            printable_sequences = re.findall(rb'[a-zA-Z0-9\s\.,;:!\?\-\(\)\'\"\r\n]{4,}', content)
            extracted_context = "\n".join([seq.decode('utf-8', errors='ignore').strip() for seq in printable_sequences])
                
        elif file_ext in ['.png', '.jpg', '.jpeg', '.jpe', '.webp', '.bmp', '.gif', '.tiff']:
            content_type = 'image'
            image = Image.open(io.BytesIO(content))
            if image.width * image.height > 16_000_000:
                raise HTTPException(status_code=413, detail="Demo image is too large")
            image.thumbnail((2048, 2048))
            buffered = io.BytesIO()
            image.convert('RGB').save(buffered, format="JPEG")
            encoded_image = base64.b64encode(buffered.getvalue()).decode('utf-8')
            extracted_context = encoded_image
            
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported file format: {file_ext}")

        return {
            "status": "success",
            "content_type": content_type,
            "context": extracted_context,
            "filename": file.filename
        }
        
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Unable to process the demo file")

@app.post("/api/chat")  # send a message and get AI response (with SSE streaming)
async def chat_endpoint(request: ChatRequest, background_tasks: BackgroundTasks):
    if len(request.message) > 12000 or len(request.context or "") > 8_000_000:
        raise HTTPException(status_code=413, detail="Demo request is too large")
    if not GROQ_API_KEY or not GROQ_API_KEY.strip() or GROQ_API_KEY.strip().lower().startswith(("your_", "replace_")):
        raise HTTPException(status_code=503, detail="AI service is not configured")
    if not request.session_id:
        request.session_id = create_session(request.message[:30] + "...")
    
    # Context Logic
    if request.context and request.content_type:
        update_session_context(request.session_id, request.context, request.content_type)
        current_context = request.context
        current_content_type = request.content_type
    else:
        stored = get_session_context(request.session_id)
        current_context = stored.get("context")
        current_content_type = stored.get("content_type")

    # Save the user's message to SQLite
    save_message(request.session_id, "user", request.message)
    
    # Grab short-term history (current session)
    chat_history = get_chat_history(request.session_id)

    # Fetch long-term memory (summaries of past sessions)
    # Do not mix medical summaries from other sessions without authenticated ownership.
    long_term_memories = []

    # Generate response (SSE streaming)
    def sse_event_generator():
        full_response = ""
        yield f"data: SESSION_ID:{request.session_id}\n\n"
        
        try:
            for chunk in stream_chat_response(
                chat_history=chat_history,
                context=current_context,
                content_type=current_content_type,
                user_text=request.message,
                long_term_memories=long_term_memories
            ):
                full_response += chunk
                # Standard SSE has issues with raw newlines in 'data:' chunks.
                # We replace \n with \r (carriage return) which frontend will swap back.
                safe_chunk = chunk.replace("\n", "\r")
                yield f"data: {safe_chunk}\n\n"
        except AIServiceUnavailable:
            yield "data: The AI service is unavailable. Do not rely on an incomplete answer for medical decisions.\n\n"
            yield "data: [DONE]\n\n"
            return

        # Save assistant reply
        save_message(request.session_id, "assistant", full_response)

        yield "data: [DONE]\n\n"

    return StreamingResponse(sse_event_generator(), media_type="text/event-stream")

# --- Static File Serving (Connect Frontend) ---

# Get the absolute path to the frontend directory
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIST = os.path.join(BASE_DIR, "..", "frontend")

# Mount the static files (compiled React app or vanilla HTML)
if os.path.exists(FRONTEND_DIST):
    frontend_root = Path(FRONTEND_DIST).resolve()

    @app.get("/{rest_of_path:path}")
    async def serve_frontend(rest_of_path: str):
        file_path = (frontend_root / rest_of_path).resolve()
        if not file_path.is_relative_to(frontend_root):
            raise HTTPException(status_code=404, detail="Not found")
        if file_path.is_file():
            return FileResponse(file_path)
        if rest_of_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(frontend_root / "index.html")
else:
    print(f"Warning: Frontend build directory not found at {FRONTEND_DIST}. Run 'npm run build' in the frontend folder.")