"""
Single-Impurity Anderson Model (SIAM) Hamiltonian and exact ground-state energy.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
from scipy.sparse import lil_matrix
from scipy.sparse.linalg import eigsh


@dataclass(frozen=True)
class SIAMHamiltonian:
    """
    SIAM integrals and FCI sector metadata.
    """

    num_orbitals: int
    h1e: np.ndarray
    h2e: np.ndarray
    nelec: tuple[int, int]
    fci_dim: int

    @property
    def num_qubits(self) -> int:
        """Two qubits per spatial orbital (spin-up and spin-down)."""
        return 2 * self.num_orbitals


def fci_dimension(num_orbitals: int, nelec: tuple[int, int] | None = None) -> int:
    """
    Return FCI subspace dimension for `num_orbitals` and `nelec = (n_alpha, n_beta)`.
    """
    if num_orbitals < 1:
        raise ValueError("num_orbitals must be >= 1")
    n_alpha, n_beta = nelec if nelec is not None else (num_orbitals // 2, num_orbitals // 2)
    return math.comb(num_orbitals, n_alpha) * math.comb(num_orbitals, n_beta)


def build_siam_integrals(
    num_orbitals: int,
    *,
    v: float = 1.0,
    t: float = 1.0,
    u: float = 10.0,
    impurity_index: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Build one-body (`h1e`) and two-body (`h2e`) integrals matching the testbed SIAM.
    """
    if num_orbitals < 2:
        raise ValueError("num_orbitals must be >= 2")
    if not (0 <= impurity_index < num_orbitals):
        raise ValueError("impurity_index out of range")

    n_bath = num_orbitals - 1
    eps = -0.5 * u

    h1e = np.zeros((num_orbitals, num_orbitals), dtype=np.float64)
    if n_bath > 1:
        bath_hop = -t * np.diag(np.ones(n_bath - 1), k=1) - t * np.diag(np.ones(n_bath - 1), k=-1)
        h1e[1:, 1:] = bath_hop

    if impurity_index + 1 < num_orbitals:
        h1e[impurity_index, impurity_index + 1] = -v
        h1e[impurity_index + 1, impurity_index] = -v
    h1e[impurity_index, impurity_index] = eps

    h2e = np.zeros((num_orbitals, num_orbitals, num_orbitals, num_orbitals), dtype=np.float64)
    h2e[impurity_index, impurity_index, impurity_index, impurity_index] = u
    return h1e, h2e


def _det_to_mask(occ: tuple[int, ...]) -> int:
    mask = 0
    for orb in occ:
        mask |= 1 << orb
    return mask


def _cre_ann_sign(mask: int, orb: int) -> tuple[int, int] | None:
    """
    Annihilate electron at `orb` in `mask`.
    Returns: `(new_mask, parity_sign)` or `None`.
    """
    if not (mask & (1 << orb)):
        return None
    parity = (mask & ((1 << orb) - 1)).bit_count()
    sign = -1 if (parity % 2) else 1
    return mask ^ (1 << orb), sign


def _apply_one_body_spin(
    det_mask: int,
    det_index: dict[int, int],
    h1e: np.ndarray,
    num_orbitals: int,
) -> list[tuple[int, float]]:
    """
    Apply `sum_{p,q} h1e[p,q] a^dagger_p a_q` on a single spin determinant.
    """
    terms: dict[int, float] = {}
    for p in range(num_orbitals):
        for q in range(num_orbitals):
            val = float(h1e[p, q])
            if val == 0.0:
                continue
            step1 = _cre_ann_sign(det_mask, q)
            if step1 is None:
                continue
            mid_mask, s1 = step1
            if mid_mask & (1 << p):
                continue
            parity_p = (mid_mask & ((1 << p) - 1)).bit_count()
            s2 = -1 if (parity_p % 2) else 1
            new_mask= mid_mask | (1 << p)
            target_idx = det_index.get(new_mask)
            if target_idx is not None:
                terms[target_idx] = terms.get(target_idx, 0.0) + val * s1 * s2
    return list(terms.items())


def exact_ground_state_energy(hamiltonian: SIAMHamiltonian) -> float:
    """
    Compute exact ground-state energy in the `(n_alpha, n_beta)` FCI subspace.
    """
    norb = hamiltonian.num_orbitals
    n_alpha, n_beta = hamiltonian.nelec
    h1e = hamiltonian.h1e
    h2e = hamiltonian.h2e

    alpha_dets = [_det_to_mask(c) for c in itertools.combinations(range(norb), n_alpha)]
    beta_dets = [_det_to_mask(c) for c in itertools.combinations(range(norb), n_beta)]
    alpha_idx = {m: i for i, m in enumerate(alpha_dets)}
    beta_idx = {m: i for i, m in enumerate(beta_dets)}

    n_a = len(alpha_dets)
    n_b = len(beta_dets)
    dim = n_a * n_b
    mat = lil_matrix((dim, dim), dtype=np.float64)

    alpha_1b = [_apply_one_body_spin(m, alpha_idx, h1e, norb) for m in alpha_dets]
    beta_1b = [_apply_one_body_spin(m, beta_idx, h1e, norb) for m in beta_dets]

    for ia in range(n_a):
        for ib in range(n_b):
            row = ia * n_b + ib
            for ja, coeff in alpha_1b[ia]:
                mat[row, ja * n_b + ib] += coeff
            for jb, coeff in beta_1b[ib]:
                mat[row, ia * n_b + jb] += coeff

    nz_indices = np.argwhere(h2e != 0.0)
    for p, q, r, s in nz_indices:
        val = float(h2e[p, q, r, s])
        half_val = 0.5 * val

        # Same-spin (alpha-alpha and beta-beta)
        for spin_dets, spin_idx, is_alpha in (
            (alpha_dets, alpha_idx, True),
            (beta_dets, beta_idx, False),
        ):
            for i_s, m0 in enumerate(spin_dets):
                step1 = _cre_ann_sign(m0, int(s))
                if step1 is None:
                    continue
                m1, s1 = step1
                step2 = _cre_ann_sign(m1, int(q))
                if step2 is None:
                    continue
                m2, s2 = step2
                if m2 & (1 << int(r)):
                    continue
                s3 = -1 if ((m2 & ((1 << int(r)) - 1)).bit_count() % 2) else 1
                m3 = m2 | (1 << int(r))
                if m3 & (1 << int(p)):
                    continue
                s4 = -1 if ((m3 & ((1 << int(p)) - 1)).bit_count() % 2) else 1
                m4 = m3 | (1 << int(p))
                j_s = spin_idx.get(m4)
                if j_s is not None:
                    total_coeff = half_val * s1 * s2 * s3 * s4
                    if is_alpha:
                        for ib in range(n_b):
                            mat[i_s * n_b + ib, j_s * n_b + ib] += total_coeff
                    else:
                        for ia in range(n_a):
                            mat[ia * n_b + i_s, ia * n_b + j_s] += total_coeff

        # Opposite-spin (alpha-beta and beta-alpha)
        for ia, ma0 in enumerate(alpha_dets):
            s_q = _cre_ann_sign(ma0, int(q))
            if s_q is None:
                continue
            ma1, sign_q = s_q
            if ma1 & (1 << int(p)):
                continue
            sign_p = -1 if ((ma1 & ((1 << int(p)) - 1)).bit_count() % 2) else 1
            ma2 = ma1 | (1 << int(p))
            ja = alpha_idx.get(ma2)
            if ja is None:
                continue

            for ib, mb0 in enumerate(beta_dets):
                c_s = _cre_ann_sign(mb0, int(s))
                if c_s is None:
                    continue
                mb1, sign_s = c_s
                if mb1 & (1 << int(r)):
                    continue
                sign_r = -1 if ((mb1 & ((1 << int(r)) - 1)).bit_count() % 2) else 1
                mb2 = mb1 | (1 << int(r))
                jb = beta_idx.get(mb2)
                if jb is not None:
                    mat[ia * n_b + ib, ja * n_b + jb] += (
                        val * sign_q * sign_p * sign_s * sign_r
                    )

    csr = mat.tocsr()
    if dim <= 64:
        return float(np.linalg.eigvalsh(csr.toarray())[0])
    evals = eigsh(csr, k=1, which="SA", return_eigenvectors=False)
    return float(np.min(evals))


def get_siam_hamiltonian_and_energy(
    num_orbitals: int,
    *,
    v: float = 1.0,
    t: float = 1.0,
    u: float = 10.0,
    impurity_index: int = 0,
    nelec: tuple[int, int] | None = None,
) -> tuple[SIAMHamiltonian, float]:
    """
    Return `(hamiltonian, exact_energy)` for `num_orbitals` spatial orbitals.
    """
    resolved_nelec = nelec if nelec is not None else (num_orbitals // 2, num_orbitals // 2)
    h1e, h2e = build_siam_integrals(
        num_orbitals,
        v=v,
        t=t,
        u=u,
        impurity_index=impurity_index,
    )
    hamiltonian = SIAMHamiltonian(
        num_orbitals=num_orbitals,
        h1e=h1e,
        h2e=h2e,
        nelec=resolved_nelec,
        fci_dim=fci_dimension(num_orbitals, resolved_nelec),
    )
    return hamiltonian, exact_ground_state_energy(hamiltonian)
