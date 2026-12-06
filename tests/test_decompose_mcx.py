from __future__ import annotations

import itertools
import random

import pytest
from qiskit import QuantumCircuit
from qiskit.quantum_info import Operator
from qiskit.transpiler import PassManager, generate_preset_pass_manager

from cstcompiler.backbone import HRSENode, max_covered_leaves
from cstcompiler.clause_pack import cst_to_oracle
from cstcompiler.decompose_mcx import DecomposeMCX
from cstcompiler.numpy_context import build_numpy_context
from cstcompiler.synthesis import grow_cst

from tests.utils import random_kcnf

CLIFFORD_T = ["h", "s", "sdg", "t", "tdg", "x", "cx"]


def _clifford_t_depth(circuit: QuantumCircuit) -> int:
    pm = generate_preset_pass_manager(optimization_level=0, basis_gates=CLIFFORD_T)
    pm.pre_init = PassManager([DecomposeMCX()])
    return pm.run(circuit).depth()


def _disjoint_mcx(k: int, controls: int = 4) -> QuantumCircuit:
    """k MCX gates on disjoint wires, plus two idle qubits per gate to lend."""
    width = controls + 1
    circuit = QuantumCircuit(k * width + 2 * k)
    for i in range(k):
        circuit.mcx(list(range(i * width, i * width + controls)), i * width + controls)
    return circuit


def _small_oracles():
    """Oracles of at most 9 qubits that contain an MCX with 3 or more controls."""
    for n, k, m in itertools.product((3, 4, 5), (3, 4), (2, 3, 4, 5)):
        if k > n:
            continue
        clauses = random_kcnf(n, m, k, random.Random(f"decompose-mcx-{n}-{k}-{m}"))
        ctx = build_numpy_context(clauses)
        assert ctx is not None
        for budget in range(1, 10 - ctx.n_vars):
            if max_covered_leaves(budget) < m:
                continue
            hrse_root = HRSENode.new(m, budget)
            assert hrse_root is not None
            grow_result = grow_cst(hrse_root, list(clauses))
            assert grow_result is not None
            root, _ = grow_result
            assert root is not None
            oracle, _, _ = cst_to_oracle(root, ctx)
            if any(inst.operation.name == "mcx" and inst.operation.num_ctrl_qubits >= 3 for inst in oracle.data):
                yield pytest.param(oracle, id=f"n{n}-k{k}-m{m}-budget{budget}")


@pytest.mark.parametrize("oracle", list(_small_oracles()))
def test__DecomposeMCX__preserves_the_oracle_unitary(oracle):
    decomposed = PassManager([DecomposeMCX()]).run(oracle)
    assert "mcx" not in decomposed.count_ops()
    assert Operator(decomposed).equiv(Operator(oracle))


def test__DecomposeMCX__keeps_disjoint_mcx_gates_parallel():
    depths = {k: _clifford_t_depth(_disjoint_mcx(k)) for k in (1, 2, 4, 8)}
    assert len(set(depths.values())) == 1, f"Clifford+T depth grew with the number of parallel MCX gates: {depths}"


def test__DecomposeMCX__leaves_an_mcx_with_no_qubits_to_lend():
    circuit = QuantumCircuit(5)
    circuit.mcx([0, 1, 2, 3], 4)
    assert PassManager([DecomposeMCX()]).run(circuit) == circuit
