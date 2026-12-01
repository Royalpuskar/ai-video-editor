# Frameforge

A local-first video editing prototype. Import a video, preview it, set trim in/out points, and export the selected section as WebM in browsers that support `MediaRecorder`.

## Run it

Open [index.html](index.html) in a current desktop browser. No install or build step is required. The video file is read locally by the browser and is not uploaded by this prototype.

## Current features

- Local video import and preview
- Playback and seeking
- In/out trim controls
- WebM export through the browser's media capture APIs
- Responsive editor layout

## AI integration

The interface outlines a future AI assistant for edit planning, captions, and shot lists. It does not currently call an AI model. Add a server-side provider adapter before enabling model requests; keep API keys on the server and configure request budgets there.

Token availability and cost depend on the connected provider, model, and account plan. This project does not provide or guarantee billions of tokens or unlimited usage.

## Limitations

This is an early single-clip prototype, not a full nonlinear editor. Export depends on browser codec support and records real-time playback, so long clips take as long as their playback duration. Multi-track editing, captions, projects, and AI provider connections are future work.
