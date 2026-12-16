.PHONY: install dev-api dev-web build serve test lint

install:
	python -m pip install -r requirements-dev.txt
	cd frontend && npm ci

dev-api:
	cd backend && python manage.py runserver 8000

dev-web:
	cd frontend && npm run dev

build:
	cd frontend && npm run build

serve: build
	cd backend && DEBUG=0 SECRET_KEY=local-prod-check gunicorn config.wsgi --bind 127.0.0.1:8000 --workers 2 --threads 4

test:
	python -m pytest
	cd frontend && npm test

lint:
	ruff check . && ruff format --check .
	cd frontend && npx oxlint && npm run typecheck
