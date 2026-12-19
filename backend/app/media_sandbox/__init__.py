"""Media sandbox: runs ffprobe and FFmpeg on untrusted media without network, secrets or a writable image.

The sandbox container (``docker-compose.yml`` service ``media-sandbox``, ADR-013) shares only a spool volume
with the media dispatcher. The dispatcher writes a typed job (``protocol.JobEnvelope``) and its input files;
the sandbox validates the job again, builds every argv itself from the validated values, runs each tool under
resource limits and writes a typed result. Nothing in a job file is ever executed.

The package imports only the standard library and pydantic, so the sandbox image needs nothing else from the
application (``tests/unit/test_sandbox_imports.py``).
"""
