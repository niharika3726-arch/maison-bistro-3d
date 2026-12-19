# Maison Bistro — 3D Gastronomy & Artisan Bakery

Full-stack Python restaurant web application built with **FastAPI**, **SQLite**, **Three.js**, and **CSS 3D**.

## Key Features
1. **Sunset Scroll (Home Page):** Scroll-driven atmospheric lighting, background color interpolation (Morning Cream -> Golden Hour -> Sunset Terracotta -> Candlelit Espresso), interactive Sun Slider, and dynamic 3D food scene lighting.
2. **3D Book-Flip Menu with CSS Page Curl:** Interactive culinary menu book with realistic 3D page-turn + curled corner shadow animation across 4 themed categories (*Starters*, *Wood-Fired*, *Bakery*, *Desserts*), each with its own food-inspired backdrop.
3. **3D Dining Table Cart & Live Paper Check:** Interactive 3D oak dining table where every ordered dish physically appears on ceramic plates with floating `+ / -` quantity steppers, paired with a live paper check supporting tip selection (`15%`, `18%`, `20%`, `Custom`) and SQLite order persistence.

## Run Locally
```bash
pip install -r requirements.txt
uvicorn app:app --reload --port 8000
```
Then open `http://127.0.0.1:8000` in your browser.
