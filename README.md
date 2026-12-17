# Sonexa — AI Song Judge

**Live Site:** https://www.sonexa.space/

Sonexa is a stateless, single-page web application that evaluates uploaded audio tracks against any user-defined creative scenario using Google Gemini.

## Features

- **Launch & Judging Experience:** Full-screen launch overlay (`bg2.mp4`) leading into a streamlined single-page evaluator (`bg1.mp4`).
- **Custom Scenarios:** Describe any scene, mood, instrumentation brief, or story (`3–1000` characters), or pick one of the built-in example presets.
- **Direct Audio Upload & Preview:** Drag-and-drop or select `.aac`, `.flac`, `.m4a`, `.mp3`, `.mp4`, `.ogg`, `.wav`, or `.webm` files (up to `14 MB`), with instant in-browser playback and live upload progress.
- **5-Metric AI Rubric (`/100`):**
  - **Scenario Fit** (`/30`)
  - **Creativity** (`/25`)
  - **Storytelling** (`/20`)
  - **Composition** (`/15`)
  - **Impact** (`/10`)
- **Actionable Feedback:** Returns a fit badge (`Top Contender`, `Strong Fit`, `Moderate Fit`, or `Weak Fit`), detected genre/BPM specs, an AI critique, up to 3 tailored improvement tips, and a **Copy Result** summary button.
- **Client-Side Persistence:** Saves your current scenario, latest result, and last 5 checks locally in browser `localStorage` (`sonexa_scenario`, `sonexa_last_result`, `sonexa_history`) so work stays intact across reloads without storing user data on the server.
- **Production Safeguards:** Processes audio strictly in memory (nothing saved to disk), caches repeat evaluations in a bounded in-memory LRU cache (`128` entries), and enforces sliding-window per-IP rate limiting.

## Project Structure

```text
.
├── js/
│   └── index.js             # Client logic, XHR upload progress, UI rendering, localStorage
├── python/
│   ├── analyzer.py          # Gemini audio evaluation, rubric prompt, model fallback, LRU cache
│   ├── app.py               # FastAPI server, validation, rate limiting, static serving
│   └── requirements.txt     # Python dependencies (fastapi, uvicorn, python-multipart)
└── static/
    ├── bg1.mp4              # Main evaluator background video
    ├── bg2.mp4              # Launch screen background video
    ├── favicon.svg          # SVG waveform favicon
    ├── index.html           # Single-page frontend & SEO/Open Graph meta tags
    └── style.css            # Responsive dark UI styles
```