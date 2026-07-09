.PHONY: install models test serve docker-build

install:
	pip install -e ".[dev]"

models:
	python -m spacy download fr_core_news_lg
	python -m spacy download en_core_web_lg

test:
	pytest -v

serve:
	piihole serve

docker-build:
	docker build -t piihole .
