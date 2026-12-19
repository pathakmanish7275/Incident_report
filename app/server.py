"""FastAPI app. Endpoints:
  GET  /                              one-page workspace (static/index.html)
  GET  /api/samples                   sample reports (report/service/time only — no expectations)
  GET  /api/scenario                  mock evidence, for editing deploy timestamps etc.
  POST /api/incidents                 TriageInput -> TriageResult (revision 1)
  POST /api/incidents/{id}/reassess   TriageInput -> TriageResult (revision n+1)
  GET  /api/incidents/{id}            latest result, ticket, proposals, trace
  POST /api/approvals/{pid}/approve   {operator, service, from_version, to_version}
  POST /api/approvals/{pid}/reject    {operator, reason}
"""
from fastapi import FastAPI

app = FastAPI(title="Relay")
