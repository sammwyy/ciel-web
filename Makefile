PYTHON ?= python3
PORT ?= 8000

.PHONY: build build-offline check serve clean

build:
	$(PYTHON) build.py

build-offline:
	$(PYTHON) build.py --offline

check: build
	$(PYTHON) build.py --check

serve: build
	$(PYTHON) -m http.server --directory dist $(PORT)

clean:
	rm -rf dist
