from . import facebook, google, x, youtube

# Add a new source type here: write one module with fetch(db, sources, now) and register it.
ADAPTERS = {"x": x.fetch, "youtube": youtube.fetch, "google": google.fetch, "facebook": facebook.fetch}
KINDS = ["x", "facebook", "youtube", "google", "epaper"]
