# Design

Introduce a provider policy wrapper shared by extractor, summarizer, and keyword model. Keys use
SHA-256 over normalized content, model, prompt version, and schema/version. Cache only sanitized
validated payloads; never cache failures or malformed responses.
