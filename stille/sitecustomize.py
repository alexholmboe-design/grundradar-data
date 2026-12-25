"""Fejlbeskeder viser fil og linjenummer, men aldrig selve kodelinjen (loggen er offentlig)."""
import linecache
import sys
import traceback

linecache.getline = lambda *a, **k: ""
linecache.getlines = lambda *a, **k: []
linecache.updatecache = lambda *a, **k: []
sys.excepthook = lambda t, v, tb: traceback.print_exception(t, v, tb)
