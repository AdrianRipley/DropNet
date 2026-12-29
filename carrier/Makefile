# SPDX-License-Identifier: GPL-3.0-or-later
CC = gcc
FLAGS = -std=c11 -Wall -Wextra -Wpedantic -Werror -Icore
CORE = $(wildcard core/*.c)
HEADERS = core/carrier.h core/internal.h
UNIT = tests/unit.c tests/radio.c tests/ram.h zephyr/src/radio.h
SAN = -fno-omit-frame-pointer -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie
.PHONY: all test differential fuzz interop sizes clean
all: build/host.so

build:
	mkdir -p $@

build/host.so: $(CORE) host/bridge.c $(HEADERS) | build
	$(CC) $(FLAGS) -O2 -DDN_CAP=2048 -shared -fPIC $(filter %.c,$^) -o $@

build/fixtures.so: $(CORE) tests/fixtures.c tests/ram.h $(HEADERS) | build
	$(CC) $(FLAGS) -O2 -DDN_CAP=512 -DDN_FIXTURES -shared -fPIC $(filter %.c,$^) -o $@

build/unit: $(CORE) $(UNIT) $(HEADERS) | build
	$(CC) $(FLAGS) -O2 $(filter %.c,$^) -o $@

build/sanitize: $(CORE) $(UNIT) $(HEADERS) | build
	$(CC) $(FLAGS) -g -O1 $(SAN) $(filter %.c,$^) -o $@

build/profile-%: $(CORE) tests/profile.c tests/ram.h $(HEADERS) | build
	$(CC) $(FLAGS) -O2 -DDN_CAP=$* $(filter %.c,$^) -o $@

test: build/unit build/fixtures.so build/profile-256 build/profile-2048 build/host.so differential
	build/unit
	build/profile-256
	build/profile-2048
	python3 tests/vectors.py
	python3 tests/driver.py

differential: build/fixtures.so
	python3 -B tests/differential.py

fuzz: build/sanitize
	build/sanitize 246813579

interop: build/host.so
	cd .. && PYTHONDONTWRITEBYTECODE=1 python3 carrier/tests/interop.py

sizes: | build
	@set -e; for n in 32 256 2048; do \
	  $(CC) $(FLAGS) -Os -DDN_CAP=$$n $(CORE) tests/size.c -o build/size-$$n; \
	  build/size-$$n; size build/size-$$n; \
	done

OUTPUTS = $(wildcard build/host.so build/fixtures.so build/unit build/sanitize \
                    build/profile-256 build/profile-2048 build/size-32 build/size-256 build/size-2048)
clean:
	$(if $(OUTPUTS),rm -- $(OUTPUTS),:)
