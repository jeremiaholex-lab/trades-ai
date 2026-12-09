"""Local read-only dashboard: live account + journal visualization.

The dashboard only READS (broker account/positions + the SQLite journal).
It has no order-placement endpoints and binds to 127.0.0.1 by default.
"""