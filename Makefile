PYTHON ?= python3
PORT ?= 8000

.PHONY: build check serve clean

build:
	$(PYTHON) build.py

check: build
	$(PYTHON) build.py --check

serve: build
	$(PYTHON) -m http.server --directory dist $(PORT)

clean:
	rm -rf dist
