.PHONY: test bench verify serve

test:
	cd app && python3 -m unittest discover -s tests -t . -v

bench:
	python3 bench/bench.py

verify: test bench

serve:
	python3 -m http.server -d app/site 8000
