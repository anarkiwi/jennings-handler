"""Connect fetched operands to their physical RAM definitions and external writers."""

import numpy as np
from jennings.provenance import Values
from vagrant_moses import regnames, smc
from vagrant_moses.machine import ACCESS_CHIPS

from .history import _storage as storage

_RAM = ACCESS_CHIPS.index("ram")


class Sources:
    """Address-ordered RAM stores from the CPU and external bus masters."""

    def __init__(self, history, events, external, boundaries):
        self.values = Values(
            history, events, events["chip"] == _RAM, external=external, boundaries=boundaries
        )
        self.other = np.argsort(external["addr"], kind="stable")
        self.addresses = external["addr"][self.other]

    def _previous(self, address, cycle):
        """Latest preceding RAM store, preferring named DMA or host edits."""
        values = self.values
        last = -1
        found = None
        for addresses, order, rows in (
            (values.addresses, values.stores, values.accesses),
            (self.addresses, self.other, values.external),
        ):
            lo = addresses.searchsorted(address)
            hi = addresses.searchsorted(address, "right")
            indices = order[lo:hi]
            cutoff = rows["cycle"].searchsorted(cycle)
            pos = indices.searchsorted(cutoff)
            if pos:
                i = int(indices[pos - 1])
                row = rows[i]
                if int(row["cycle"]) >= last:
                    last = int(row["cycle"])
                    found = (i if rows is values.accesses else None, row)
        return found

    def _ram(self, address, cycle, value):
        previous = self._previous(address, cycle)
        if not previous:
            return None, {"boundary": "initial or unobserved RAM"}
        k, row = previous
        if int(row["value"]) != value:
            return None, {"boundary": "unobserved RAM change"}
        kind = smc.WRITERS[row["kind"]] if k is None else "cpu"
        evidence = {
            "writer": {"kind": kind, "cycle": int(row["cycle"]), "address": address, "value": value}
        }
        if k is not None:
            evidence["writer"]["pc"] = int(row["pc"])
            if row["dummy"] or row["op"] >= 256:
                k = None
                kind = "implicit RAM store"
        if k is None:
            evidence["boundary"] = kind
        return k, evidence

    def read(self, k):
        row = self.values.accesses[k]
        address = int(row["addr"])
        if row["chip"] == _RAM:
            _, evidence = self._ram(address, int(row["cycle"]), int(row["value"]))
            evidence.setdefault("boundary", "unbound RAM store")
            return evidence
        chip = ACCESS_CHIPS[row["chip"]]
        result = {"boundary": chip}
        reg = regnames.lookup(address)
        if reg and reg.name.startswith(chip.upper() + "_"):
            result["register"] = reg._asdict()
        return result

    def _operand(self, i, offset):
        row = self.values.history[i]
        address = (int(row["pc"]) + offset) & 65535
        chip = storage(address, int(row["mapping"]))
        value = int(row["bytes"][offset])
        info = {"operand": {"address": address, "value": value, "storage": chip}}
        if chip != "ram":
            return None, {**info, "boundary": chip}
        previous, evidence = self._ram(address, int(row["cycle"]), value)
        return previous, {**info, **evidence}

    def graph(self, event, selection):
        """Expand the definition graph iteratively through stores to instruction operands."""

        def origin(k):
            return self.values.origin(k, addressed=selection.addressed, control=selection.control)

        graph = origin(event)
        links = {}
        writers = {}
        pending = list(graph)
        while pending:
            key = pending.pop()
            _, opcode = self._operand(key[0], 0)
            if "writer" in opcode:
                graph[key][("opcode", 0)] = None
            for source, parent in graph[key].items():
                if not isinstance(source, tuple) or parent is not None:
                    continue
                if source[0] == "read":
                    links[key, source] = self.read(source[1])
                if source[0] not in ("O", "opcode"):
                    continue
                k, info = self._operand(key[0], source[1])
                links[key, source] = info
                if k is None:
                    continue
                if k not in writers:
                    prior = origin(k)
                    writers[k] = next(iter(prior), None)
                    for node, inputs in prior.items():
                        if node not in graph:
                            graph[node] = inputs
                            pending.append(node)
                graph[key][source] = writers[k]
                if writers[k] is None:
                    info["boundary"] = "unbound RAM store"
        return graph, links
