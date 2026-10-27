# flinch

Detecting AI agents posing as real people inside apps, from how a session moves and reacts.

**Live site:** https://www.flinchhq.dev/

The page includes a small in-browser "flinch test" that compares your reaction times and mouse path with a script's. It runs entirely in your browser and sends nothing anywhere.

## Files
- `index.html`: the whole site (styles and script inline).
- `og.png`: the 1200×630 preview image shown when the link is shared.
- `prototype/`: the working detector. A capture SDK, a FastAPI scoring server, a game and a quiz to test on, a live dashboard, and a "zoo" of scripted bots and LLM agents that attack it. See [prototype/README.md](prototype/README.md).

## Contact
Aadit, aadit.a.fadia@gmail.com
