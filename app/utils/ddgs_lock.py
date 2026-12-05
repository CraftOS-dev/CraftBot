"""
DuckDuckGo Search Lock

The web_search action's DuckDuckGo search (the ddgs package) builds primp
HTTP clients inside every search, and primp calls into Python logging while
it builds one. Two threads building at once can deadlock against the GIL,
which freezes the whole process: every thread, the event loop included.
web_search holds this lock for each DuckDuckGo search, so parallel calls
search one at a time.

"""

import threading

DDGS_LOCK = threading.Lock()
