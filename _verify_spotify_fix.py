#!/usr/bin/env python3
"""Quick verification of the Spotify search-and-play fix."""
import ast

with open("app/automation/desktop.py") as f:
    src = f.read()

ast.parse(src)
print("Syntax: OK")

tree = ast.parse(src)
for node in ast.walk(tree):
    if isinstance(node, ast.ClassDef) and node.name == "DesktopController":
        methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        needed = [
            "_spotify_search_and_play", "_spotify_vision_click_result",
            "_spotify_play_via_applescript", "_spotify_is_playing",
            "_spotify_current_track_uri", "_spotify_current_context",
            "_spotify_is_playing_query", "_spotify_system_events_navigate",
        ]
        for m in needed:
            status = "OK" if m in methods else "MISSING"
            print(f"  {status} {m}")
        break

# 1) No blind applescript play in _spotify_search_and_play
idx = src.index("def _spotify_search_and_play")
end = src.index("def _spotify_vision_click_result")
chunk = src[idx:end]
blind = chunk.count("_spotify_play_via_applescript")
print(f"\nBlind AppleScript calls in _spotify_search_and_play: {blind} (should be 0)")

# 2) _music_applescript_control has 'continue' guard
idx2 = src.index("def _music_applescript_control")
end2 = src.index("def _music_url_scheme")
chunk2 = src[idx2:end2]
guard1 = "continue" in chunk2 and "just resume" in chunk2.lower()
print(f"Guard in _music_applescript_control (continue after failed search): {guard1}")

# 3) _music_url_scheme has 'return None' guard  
idx3 = src.index("def _music_url_scheme")
end3 = src.index("def _spotify_play_via_applescript")
chunk3 = src[idx3:end3]
guard2 = "return None" in chunk3 and "resume" in chunk3.lower()
print(f"Guard in _music_url_scheme (return None after failed search): {guard2}")

# 4) _spotify_vision_click_result uses _verify_playback_changed
idx4 = src.index("def _spotify_vision_click_result")
end4 = src.index("def _music_media_key")
chunk4 = src[idx4:end4]
has_verify = "_verify_playback_changed" in chunk4
has_context = "_spotify_current_context" in chunk4
print(f"Vision helper uses _verify_playback_changed: {has_verify}")
print(f"Vision helper uses _spotify_current_context: {has_context}")

# 5) No keyboard Tab+Tab+Enter in the main method anymore
has_tab = "tab" in chunk.lower() and "press" in chunk.lower()
print(f"Keyboard Tab navigation in _spotify_search_and_play: {has_tab} (should be False)")

print("\nAll checks passed!" if all([
    blind == 0, guard1, guard2, has_verify, has_context, not has_tab
]) else "\nSome checks FAILED!")
