# VS Code extension host smoke test

Use Linux with VS Code and the Python package installed. Activate the virtual
environment containing Jennings and `jennings-handler`. Run from the source
checkout with an X display or Xvfb.

```sh
tools/check_vscode.sh
xvfb-run -a tools/check_vscode.sh
```

Set `CODE` to select another VS Code executable. Extra arguments go to VS Code.
The runner creates an isolated user profile, extension directory and workspace
in `build/` and a temporary runtime directory for short IPC socket paths.
It removes them on exit. The extension host loads the checkout's debugger
contribution and finds the adapter through the installed command on PATH.

The test assembles an ACME fixture with Jennings and launches it under the
stub ROMs. It checks language selection, stops at entry and waits for
VS Code's stack request before continuing. A conditional source breakpoint
must stop in the second call. The test verifies both source frames, reads
the stored byte and evaluates X. It saves a native `demo.jhs` checkpoint,
closes the session and starts a new one using `resume`. It checks both
frames, memory and X again, then steps back to the caller. A successful
run prints the VS Code version from the extension host. The runner fails
if the host exits before writing its completion marker.
