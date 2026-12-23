# C64 system symbols

The native debugger recognizes Commodore's RAM vectors and ROM entry
points. Try these commands in a C64 session.

```text
mem CINV 2
watch CINV-CINV_HI w
break CHROUT
break BASIC_READY
print @KERNAL_SCNKEY
```

The low byte of the IRQ vector is `CINV` ($0314) and its high byte is
`CINV_HI` ($0315). The same convention covers the BASIC and KERNAL RAM
vectors from `IERROR` to `ISAVE`, including `USRADD`.

KERNAL jump-table entries use names such as `SCNKEY` ($FF9F).
Routine bodies use qualified names such as `KERNAL_SCNKEY` ($EA87)
and `BASIC_READY` ($A474). Direct transfers show these names while
the corresponding ROM is mapped. A breakpoint set by ROM name retains
its ROM guard even if the CPU banks in RAM. The names describe standard
C64 addresses, including in sessions using `--stub`.

User labels take priority. Built-in names stay out of saved projects and
symbol exports. Drive CPUs keep their own symbols.

## Static listings

```sh
jennings-handler dis game.prg --ram-vectors
jennings-handler xref game.prg CINV --ram-vectors
jennings-handler dis game.prg --ram-vectors --source --check > game.a
```

Use `--ram-vectors` when a program follows the conventional C64 RAM layout.
An explicit label at a vector address overrides the default name.
Static descent already annotates known external ROM calls when it can
establish the banking. Use `--roms` to include verified ROM code.
