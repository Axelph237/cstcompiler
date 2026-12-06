from __future__ import annotations

from functools import cache

import numpy as np
from qiskit.circuit import ControlledGate, Operation
from qiskit.converters import circuit_to_dag, dag_to_circuit
from qiskit.dagcircuit import DAGCircuit
from qiskit.synthesis import synth_mcx_2_dirty_kg24
from qiskit.transpiler.basepasses import TransformationPass

_kg24 = cache(synth_mcx_2_dirty_kg24)


def _is_mcx(op: Operation) -> bool:
    return (
        isinstance(op, ControlledGate)
        and op.base_gate is not None
        and op.base_gate.name == "x"
        and op.num_ctrl_qubits >= 3
        and op.ctrl_state == 2 ** op.num_ctrl_qubits - 1
    )


class DecomposeMCX(TransformationPass):
    """Synthesize each MCX with Khattar–Gidney 2-dirty (arXiv:2407.17966), lending it qubits that are idle when it starts.

    HighLevelSynthesis lends an MCX the lowest-indexed clean qubits outside it without checking
    whether another gate is using them. In a ClausePack those are the next clause's input wires,
    which chains the parallel clause MCXs. Run this pass before HighLevelSynthesis, for example
    in a preset pass manager's ``pre_init`` stage.
    """

    def run(self, dag: DAGCircuit) -> DAGCircuit:
        circuit = dag_to_circuit(dag)
        n = circuit.num_qubits
        wires = [[circuit.find_bit(q).index for q in inst.qubits] for inst in circuit.data]
        uses: list[list[int]] = [[] for _ in range(n)]
        for i, qubits in enumerate(wires):
            for q in qubits:
                uses[q].append(i)
        end = len(wires)
        seen = [0] * n
        next_use = np.array([u[0] if u else end for u in uses], dtype=np.int64)
        ready = np.zeros(n, dtype=np.int64)  # gate-level layer at which each qubit falls idle
        out = circuit.copy_empty_like()

        for inst, qubits in zip(circuit.data, wires):
            for q in qubits:
                seen[q] += 1
                next_use[q] = uses[q][seen[q]] if seen[q] < len(uses[q]) else end

            synth = _kg24(inst.operation.num_ctrl_qubits) if _is_mcx(inst.operation) else None
            if synth is None or synth.num_qubits > n:
                out.append(inst)
                ready[qubits] = ready[qubits].max(initial=0) + 1
                continue

            # Lend idle qubits first, preferring those needed again furthest ahead, then the busy ones freed earliest
            start = ready[qubits].max()
            key = np.where(ready <= start, -next_use, ready + end).astype(float)
            key[qubits] = np.inf
            need = synth.num_qubits - len(qubits)
            touched = qubits + np.argpartition(key, need)[:need].tolist()
            out.compose(synth, qubits=touched, inplace=True)
            ready[touched] = ready[touched].max() + synth.depth()

        return circuit_to_dag(out)
