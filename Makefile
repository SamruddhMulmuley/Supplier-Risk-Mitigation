# Supplier Risk & Resilience - local pilot
.PHONY: setup seed backend frontend test test-pg e2e migrate migration mock-idp backend-sso digest imports

setup:
	python3 -m venv backend/.venv
	backend/.venv/bin/pip install -r backend/requirements.txt
	npm --prefix frontend install

seed:            ## drop all tables and reload the synthetic demo (dated relative to today)
	cd backend && .venv/bin/python -m app.seed

backend:         ## API on :8000 (starts embedded PostgreSQL unless DATABASE_URL is set)
	cd backend && .venv/bin/uvicorn app.main:app --port 8000 --reload

frontend:        ## UI on :5173, proxies /api to :8000
	npm --prefix frontend run dev

test:            ## calculation, data and permission tests (SQLite in memory)
	cd backend && .venv/bin/python -m pytest -q

test-pg:         ## same tests against PostgreSQL: make test-pg TEST_DATABASE_URL=postgresql://...
	cd backend && TEST_DATABASE_URL=$(TEST_DATABASE_URL) .venv/bin/python -m pytest -q

e2e:             ## browser tests (Playwright) against their own freshly seeded API and database
	npm --prefix frontend run test:e2e

migrate:         ## apply pending database migrations (the API also does this at start-up)
	cd backend && .venv/bin/alembic upgrade head

migration:       ## new migration from model changes: make migration m="add supplier tier"
	cd backend && .venv/bin/alembic revision --autogenerate -m "$(m)"

mock-idp:        ## DEV ONLY: fake OpenID Connect provider on :9000 for trying SSO locally
	cd backend && .venv/bin/uvicorn devtools.mock_idp:app --port 9000

backend-sso:     ## API in SSO mode against the mock IdP (run `make mock-idp` in another terminal)
	cd backend && AUTH_MODE=oidc OIDC_ISSUER=http://localhost:9000 OIDC_CLIENT_ID=supplier-risk-ui \
	  OIDC_APPROVER_GROUPS=scm-approvers OIDC_ANALYST_GROUPS=scm-analysts \
	  .venv/bin/uvicorn app.main:app --port 8000 --reload

digest:          ## morning summary: refresh the queue, write one HTML e-mail per person to backend/outbox/<date>/
	cd backend && .venv/bin/python -m app.digest

imports:         ## run the scheduled imports that are due now (call from cron every 15 minutes)
	cd backend && .venv/bin/python -m app.scheduler
