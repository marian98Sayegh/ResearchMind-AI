# What is (and is not) in this release

Included: backend, database migrations, dashboard, API contract, CI workflows, tests, design documents, synthetic fixture demo code (`backend/researchmind/demo.py`,
`adapters/fixture.py`: invented abstracts, labelled SYNTHETIC), the n8n workflow template (placeholder project id, no credentials), and the optional public-demo
deployment templates (`Dockerfile`, `render.yaml`, `frontend/vercel.json`, `docs/DEPLOYMENT.md`): placeholders only, every secret is declared as entered-in-the-dashboard.

Not included, on purpose: credentials and `.env`; database backups; the local test mailbox; machine-specific configuration; the original Git history; the private
human-labelled benchmark (`benchmark/`, `benchmark_negative/`: built from real third-party abstracts and a named labeller; the benchmark *tooling* is included and the two
tests that need the data skip themselves); the preserved V2 design draft; the internal pre-deployment review notes (`docs/DEPLOYMENT_AUDIT.md`); any research project, run, report or account data.
