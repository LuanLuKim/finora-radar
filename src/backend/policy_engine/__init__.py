"""Policy Engine (C12): deterministic, versioned lookup of contract terms, fees, deadlines and procedures.

The case facts fix the merchant, partner and event date. The engine returns the version in force on
that date, never the newest by default. It says so when nothing applies, a version expired or two
sources disagree. A contract reading reaches it only after a named owner approves that reading.
"""
