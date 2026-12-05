.PHONY: install test run docker-build docker-run clean

PYTHON ?= python

install:
	$(PYTHON) -m pip install -r requirements.txt

test:
	$(PYTHON) -m pytest -q

# End to end on sample data: generate, ingest, audit, replay, score, check invariants.
run:
	PYTHONPATH=src $(PYTHON) -m voiceaudit run

docker-build:
	docker build -t voiceaudit .

docker-run: docker-build
	docker run --rm voiceaudit

clean:
	rm -rf out