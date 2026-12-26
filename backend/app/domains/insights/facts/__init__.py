"""The rows behind each recommendation rule, read in one or a few queries per rule and never per row.

Every query names its columns: the scheduler reads the same facts with a role that is granted these columns
only (docs/phase-6/DESIGN.md section 9), so a contact, a bank account or a coffee shop customer cannot appear
here by accident. A query also names its unit, on top of the row level security policy.
"""
