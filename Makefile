SHELL := /bin/sh
SRC ?= $(CURDIR)/build/slopinux
HELLO ?= $(CURDIR)/build/slophello
DIST_REV := 4b13e25ecb46fe40477cdc6831c329b4dbd200f3
HELLO_REV := 71c5971816bef37f2ef4f4185ac8153037c3e382
PYTHON ?= python3
DIST_MAKE = $(MAKE) -C "$(abspath $(SRC))" -f Makefile -f "$(CURDIR)/host.mk"

.PHONY: all deps check-src check-hello check check-ssh check-kit
all: check-src
	+$(DIST_MAKE) admin-tools
	install -m 755 "$(abspath $(SRC))/build/bin/spam" "$(abspath $(SRC))/build/bin/spam-trust" .

# This is the only target that needs network access.
deps:
	@mkdir -p build
	@set -eu; fetch() { \
		if [ ! -e "$$1" ]; then \
			git init -q "$$1"; \
			git -C "$$1" fetch --no-tags --depth=1 "https://github.com/Slopinux/$$2.git" "$$3"; \
			git -C "$$1" checkout --detach "$$3"; \
		fi; \
	}; fetch "$(SRC)" slopinux "$(DIST_REV)"; fetch "$(HELLO)" slophello "$(HELLO_REV)"
	@$(MAKE) --no-print-directory check-src check-hello

check-src:
	@test "$$(git -C "$(SRC)" rev-parse HEAD)" = "$(DIST_REV)" || { echo "Expected slopinux $(DIST_REV); run make deps in a fresh checkout" >&2; exit 1; }
	@git -C "$(SRC)" diff --quiet HEAD -- || { echo "Modified distribution checkout" >&2; exit 1; }

check-hello:
	@test "$$(git -C "$(HELLO)" rev-parse HEAD)" = "$(HELLO_REV)" || { echo "Expected slophello $(HELLO_REV); run make deps in a fresh checkout" >&2; exit 1; }
	@git -C "$(HELLO)" diff --quiet HEAD -- || { echo "Modified slophello checkout" >&2; exit 1; }

check: all check-hello
	+$(DIST_MAKE) "$(abspath $(SRC))/build/.audit-slophello"
	$(PYTHON) -B test_admin.py "$(abspath $(SRC))" "$(abspath $(HELLO))"

check-ssh: all
	$(PYTHON) -B test_ssh.py

check-kit: all
	@test -n "$(KIT)" || { echo "Set KIT to an extracted toolkit directory" >&2; exit 1; }
	$(PYTHON) -IB check_kit.py "$(KIT)" "$(abspath $(SRC))"
