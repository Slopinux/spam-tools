# Additional build goal for a separate, offline host tool, read after the Makefile of
# Slopinux/spam. It changes nothing in SPAM.
ADMIN_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
$(eval $(call RUST_PROGRAM,spam-trust,$(ADMIN_DIR)trust.rs,$(SPAM_RLIB),$(SLOPCRYPTO_LIB)))
# Rust stores the source path for panic locations. It must not depend on the directory.
$(BIN)/spam-trust: private RUSTFLAGS += --remap-path-prefix=$(ADMIN_DIR)trust.rs=spam-tools/trust.rs
.PHONY: admin-tools
admin-tools: $(BUILD)/.audit-spam $(BUILD)/.audit-spam-trust
