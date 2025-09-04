from flask import Flask, request, render_template, redirect, url_for, flash
from faster_whisper import WhisperModel
import os
import tempfile
from werkzeug.exceptions import RequestEntityTooLarge

ALLOWED_EXTENSIONS = {"mp3", "wav", "flac", "au"}

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "change-me")

# Max upload size (MB) can be overridden via env var MAX_UPLOAD_MB; default 50 MB
try:
    max_mb = int(os.environ.get('MAX_UPLOAD_MB', '50'))
except Exception:
    max_mb = 50
app.config['MAX_CONTENT_LENGTH'] = max_mb * 1024 * 1024

# Initialize model lazily to avoid startup cost in dev
_model = None

def get_model():
    global _model
    if _model is None:
        # medium by default; change as needed. Auto-detect device and compute type.
        # Environment overrides:
        #  - WHISPER_DEVICE (e.g. 'cpu', 'cuda')
        #  - WHISPER_COMPUTE_TYPE (e.g. 'float32', 'float16')
        def _detect():
            # sensible defaults
            dev = 'cpu'
            compute = 'float32'
            # try to detect CUDA/MPS via torch if available
            try:
                import torch
                if getattr(torch, 'cuda', None) and torch.cuda.is_available():
                    dev = 'cuda'
                    compute = 'float16'
                elif getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available():
                    # Apple MPS: prefer float32 for stability
                    dev = 'mps'
                    compute = 'float32'
            except Exception:
                # No torch; fall back to env hints
                pass
            return dev, compute

        env_dev = os.environ.get('WHISPER_DEVICE')
        env_compute = os.environ.get('WHISPER_COMPUTE_TYPE')
        detected_dev, detected_compute = _detect()
        device = env_dev or detected_dev
        compute_type = env_compute or detected_compute
        app.logger.info(f"Initializing WhisperModel: device={device}, compute_type={compute_type}")
        _model = WhisperModel("medium", device=device, compute_type=compute_type)
    return _model

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


@app.errorhandler(RequestEntityTooLarge)
def handle_file_too_large(e):
    # Friendly flash message and redirect to index
    flash(f"Uploaded file is too large (max {max_mb} MB)", "error")
    return redirect(url_for('index'))

@app.route("/", methods=["GET"]) 
def index():
    return render_template("index.html")

@app.route("/transcribe", methods=["POST"])
def transcribe():
    if "audio" not in request.files:
        flash("No file part", "error")
        return redirect(url_for("index"))
    f = request.files["audio"]
    if f.filename == "":
        flash("No selected file", "error")
        return redirect(url_for("index"))
    if not allowed_file(f.filename):
        flash("Unsupported file type", "error")
        return redirect(url_for("index"))

    # Capture original filename for UI
    orig_filename = f.filename

    # Save to a temporary file
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(f.filename)[1]) as tmp:
        f.save(tmp.name)
        tmp_path = tmp.name

    try:
        model = get_model()
        # Optimize transcription for United States English by forcing language='en'
        multivoice = bool(request.form.get('multivoice'))
        if multivoice:
            # Try to import pydub lazily. If it's not available or the system lacks
            # the audioop/pyaudioop extension, fall back to a single-pass transcription.
            try:
                from pydub import AudioSegment
                from pydub.silence import split_on_silence
                audio = AudioSegment.from_file(tmp_path)
                chunks = split_on_silence(audio, min_silence_len=500, silence_thresh=-40, keep_silence=250)
                results = []
                cursor = 0
                for chunk in chunks:
                    # write chunk to temp file
                    with tempfile.NamedTemporaryFile(delete=False, suffix='.wav') as ctmp:
                        chunk.export(ctmp.name, format='wav')
                        cpath = ctmp.name
                    try:
                        segs, info = model.transcribe(cpath, beam_size=5, language='en', task='transcribe')
                        text_seg = " ".join([s.text.strip() for s in segs if s.text.strip()])
                        duration_ms = len(chunk)
                        results.append({
                            'text': text_seg,
                            'start_ms': cursor,
                            'end_ms': cursor + duration_ms
                        })
                    finally:
                        try:
                            os.remove(cpath)
                        except Exception:
                            pass
                    cursor += duration_ms
                # render a simple combined text with timestamps
                text = "\n\n".join([f"[{r['start_ms']/1000:.2f}s - {r['end_ms']/1000:.2f}s] {r['text']}" for r in results])
            except Exception as ie:
                # pydub or underlying audio libs not available; fall back
                app.logger.warning(f"Multivoice requested but pydub failed: {ie}")
                flash("Multivoice segmentation is unavailable on this system (missing pydub or audio libraries). Running single-pass transcription.", "warning")
                segments, info = model.transcribe(tmp_path, beam_size=5, language='en', task='transcribe')
                text = "\n".join([seg.text for seg in segments])
        else:
            segments, info = model.transcribe(tmp_path, beam_size=5, language='en', task='transcribe')
            # combine segments
            text = "\n".join([seg.text for seg in segments])
    except Exception as e:
        flash(f"Transcription error: {e}", "error")
        text = ""
    finally:
        try:
            os.remove(tmp_path)
        except Exception:
            pass

    return render_template("result.html", text=text, filename=orig_filename)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
