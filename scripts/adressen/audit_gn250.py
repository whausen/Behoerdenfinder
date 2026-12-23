#!/usr/bin/env python3
"""Run the GN250 quality audit using temporary PostGIS tables only."""
from import_gn250 import main

if __name__=="__main__":
    main(audit_only=True)
