"""The pull deployer: installs green ``main`` commits on the owner's PC
(docs/design/auto-deploy.md, REQ-OPS-CD-1 to CD-62).

It imports only the standard library, ``httpx2`` and pydantic, never the
app, so it starts fast and keeps working when app code breaks.
"""
