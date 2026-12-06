CC ?= cc
PYTHON ?= python3
PS4_CC ?= clang
PS4_LD ?= $(or $(shell command -v ld.lld-18 || command -v ld.lld),$(wildcard $(OO_PS4_TOOLCHAIN)/../../.llvm/usr/lib/llvm-18/bin/ld.lld),ld.lld)

WARNINGS := -Wall -Wextra -Wpedantic -Werror
COMMON_FLAGS := -std=c11 -O2 $(WARNINGS) -DAES256=1 -DCBC=0 -DECB=0 -DCTR=1
CORE := core/aob.c core/aob_porter.c core/config.c core/crypto.c core/protocol.c core/sfo.c core/sav1.c core/prx.c \
        core/vendor/tiny-aes/aes.c core/vendor/sha256/sha256.c
NET := net/http.c net/pairing.c net/profiles.c net/recovery_key.c net/uploads.c net/restore.c net/catalog.c net/prx_release.c
SYNC := sync/backup.c sync/save_schedule.c sync/cheats.c sync/restore.c sync/safety_net_rules.c sync/sync_state.c sync/key_transfer.c
COMMON := $(CORE) $(NET) $(SYNC) platform/config_file.c platform/config_migration.c platform/save_file.c platform/text_file.c platform/worker_lock.c platform/prx_update.c
HEADERS := $(wildcard core/*.h core/vendor/*/*.h net/*.h sync/*.h platform/*.h platform/ps4/*.h)
HOST_BACKEND := $(wildcard platform/linux_mock/*.c)
PS4_BACKEND := $(wildcard platform/ps4/*.c)
PS4_SOURCES := $(COMMON) sync/worker.c sync/scan.c sync/queue.c sync/prx_update.c $(PS4_BACKEND)
PS4_OBJECTS := $(addprefix build/ps4/,$(PS4_SOURCES:.c=.o))

.PHONY: host_test ps4 check_toolchain clean
host_test: build/host_test build/installer_test
	./build/host_test
	./build/installer_test
	$(PYTHON) tests/run_integration.py "$(CURDIR)/build/host_test"

build/host_test: $(COMMON) $(HOST_BACKEND) tests/host_test.c tests/sync_test.c tests/worker_lock_test.c tests/prx_update_test.c $(HEADERS) Makefile
	@mkdir -p $(@D)
	$(CC) $(COMMON_FLAGS) $(CFLAGS) $$(curl-config --cflags) -pthread \
	    $(filter %.c,$^) $(LDFLAGS) $$(curl-config --libs) -o $@

build/installer_test: tests/installer_test.c installer/plugins.c installer/plugins.h Makefile
	@mkdir -p $(@D)
	$(CC) $(COMMON_FLAGS) $(CFLAGS) $(filter %.c,$^) $(LDFLAGS) -o $@

ps4: check_toolchain cloud_companion.prx

check_toolchain:
	@test -n "$(OO_PS4_TOOLCHAIN)" && test -x "$(OO_PS4_TOOLCHAIN)/bin/linux/create-fself" \
	    || { printf '%s\n' 'Set OO_PS4_TOOLCHAIN to the installed OpenOrbis SDK.' >&2; exit 1; }
	@command -v "$(PS4_LD)" >/dev/null \
	    || { printf '%s\n' 'Set PS4_LD to the installed LLVM linker.' >&2; exit 1; }

build/ps4/%.o: %.c $(HEADERS) Makefile | check_toolchain
	@mkdir -p $(@D)
	$(PS4_CC) --target=x86_64-pc-freebsd12-elf --sysroot="$(OO_PS4_TOOLCHAIN)" \
	    -isystem "$(OO_PS4_TOOLCHAIN)/include" $(COMMON_FLAGS) \
	    -DCOMPANION_PS4 -fPIC -funwind-tables -c $< -o $@

cloud_companion.prx: $(PS4_OBJECTS) Makefile | check_toolchain
	$(PS4_LD) -m elf_x86_64 -pie --entry=module_start --init=module_start --fini=module_stop \
	    --script "$(OO_PS4_TOOLCHAIN)/link.x" --eh-frame-hdr \
	    -L"$(OO_PS4_TOOLCHAIN)/lib" -o build/ps4/cloud_companion.elf $(PS4_OBJECTS) \
	    -lSceLibcInternal -lkernel -lc -lSceSysmodule -lSceNet -lSceSsl -lSceHttp -lSceRandom -lSceUserService
	"$(OO_PS4_TOOLCHAIN)/bin/linux/create-fself" --in build/ps4/cloud_companion.elf \
	    --out build/ps4/cloud_companion.oelf --lib $@ --paid 0x3800000000000011

clean:
	rm -rf build cloud_companion.prx

.PHONY: installer pkg
installer: check_toolchain cloud_companion.prx
	@mkdir -p build/installer
	$(PYTHON) installer/embed.py "$(INSTALL_BASE_URL)" > build/installer/embed.S
	$(PS4_CC) --target=x86_64-pc-freebsd12-elf -c build/installer/embed.S -o build/installer/embed.o
	@set -e; for source in installer/main.c installer/plugins.c platform/ps4/log.c platform/ps4/random.c; do \
	    $(PS4_CC) --target=x86_64-pc-freebsd12-elf --sysroot="$(OO_PS4_TOOLCHAIN)" \
	        -isystem "$(OO_PS4_TOOLCHAIN)/include" $(COMMON_FLAGS) -DCOMPANION_PS4 \
	        -fPIC -funwind-tables -c "$$source" -o "build/installer/$$(basename "$$source" .c).o"; \
	done
	$(PS4_LD) -m elf_x86_64 -pie --script "$(OO_PS4_TOOLCHAIN)/link.x" --eh-frame-hdr \
	    -L"$(OO_PS4_TOOLCHAIN)/lib" -o build/installer/installer.elf \
	    "$(OO_PS4_TOOLCHAIN)/lib/crt1.o" build/installer/main.o build/installer/plugins.o \
	    build/installer/embed.o build/installer/log.o build/installer/random.o \
	    -lSceLibcInternal -lc -lkernel -lSceRandom -lSceSysmodule
	"$(OO_PS4_TOOLCHAIN)/bin/linux/create-fself" --in build/installer/installer.elf \
	    --out build/installer/installer.oelf --eboot build/installer/eboot.bin --paid 0x3800000000000011

pkg: installer
	sh installer/pkg.sh "$(OO_PS4_TOOLCHAIN)"
