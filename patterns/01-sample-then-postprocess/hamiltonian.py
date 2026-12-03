"""
Single-Impurity Anderson Model (SIAM) Hamiltonian and exact ground-state energy.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
from scipy.sparse import coo_matrix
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


def _validate_nelec(nelec: tuple[int, int], num_orbitals: int) -> tuple[int, int]:
    """
    Return validated `(n_alpha, n_beta)` electron counts within `[0, num_orbitals]`.
    """
    if isinstance(nelec, (str, bytes)) or len(nelec) != 2:
        raise ValueError("nelec must be a (n_alpha, n_beta) pair")
    n_alpha_raw, n_beta_raw = nelec
    if (
        isinstance(n_alpha_raw, bool)
        or isinstance(n_beta_raw, bool)
        or not isinstance(n_alpha_raw, (int, np.integer))
        or not isinstance(n_beta_raw, (int, np.integer))
    ):
        raise ValueError("nelec entries must be integer")
    n_alpha, n_beta = int(n_alpha_raw), int(n_beta_raw)
    if not (0 <= n_alpha <= num_orbitals and 0 <= n_beta <= num_orbitals):
        raise ValueError(
            f"nelec={(n_alpha, n_beta)} must satisfy 0 <= n_alpha, n_beta <= {num_orbitals}"
        )
    return n_alpha, n_beta


def build_siam_integrals(
    num_orbitals: int,
    *,
    v: float = 1.0,
    t: float = 1.0,
    u: float = 10.0,
    impurity_index: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Build one-body and two-body integrals for a SIAM chain with an open bath.

    `num_orbitals` counts spatial orbitals and energies (`t`, `v`. `u`) are in the same
    units of `t`, `v`, `u`. The impurity sits at spatial orbital `impurity_index` 
    with onsite energy `eps = -u / 2` (particle-hole symmetric) and couples to the 
    first site of an open bath chain formed by the remaining `num_orbitals - 1` 
    spatial orbitals. Two-body repulsion `u` is placed at `h2e[imp, imp, imp, imp]`, 
    where `h2e[p, q, r, s]` multiplies `0.5 * a†_p a†_r a_s a_q` summed over spins.
    """
    if num_orbitals < 2:
        raise ValueError("num_orbitals must be >= 2")
    if (
        isinstance(impurity_index, bool) 
        or not isinstance(impurity_index, (int, np.integer)) 
        or not (0 <= int(impurity_index) < num_orbitals)
    ):
        raise ValueError("impurity_index out of range")

    imp = int(impurity_index)
    eps = -0.5 * u
    h1e = np.zeros((num_orbitals, num_orbitals), dtype=np.float64)

    bath_sites = [idx for idx in range(num_orbitals) if idx != imp]
    for left, right in zip(bath_sites[:-1], bath_sites[1:]):
        h1e[left, right] = -t
        h1e[right, left] = -t

    first_bath = bath_sites[0]
    h1e[imp, first_bath] = -v
    h1e[first_bath, imp] = -v
    h1e[imp, imp] = eps

    h2e = np.zeros((num_orbitals, num_orbitals, num_orbitals, num_orbitals), dtype=np.float64)
    h2e[imp, imp, imp, imp] = u
    return h1e, h2e


def _det_to_mask(occ: tuple[int, ...]) -> int:
    """
    Return bitmask encoding the occupied spatial orbitals in `occ`.
    """
    mask = 0
    for orb in occ:
        mask |= 1 << orb
    return mask


def _cre_ann_sign(mask: int, orb: int) -> tuple[int, int] | None:
    """
    Returns: `(new_mask, parity_sign)` or `None` after annihilating `orb` in `mask`.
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
    Return `(target_det_index, coeff)` pairs from one-body terms on `det_mask`.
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

    Evaluates `sum_{p,q,sigma} h1e[p,q] a†_{p,sigma} a_{q,sigma}` plus
    `0.5 * sum_{p,q,r,s,sigma,tau} h2e[p,q,r,s] a†_{p,sigma} a†_{r,tau} a_{s,tau} a_{q,sigma}`
    in the same units of `t`, `v`, `u`. Assumes `h2e` satisfies
    `h2e[p, q, r, s] == h2e[q, p, s, r] == h2e[r, s, p, q]`.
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
    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []

    alpha_1b = [_apply_one_body_spin(m, alpha_idx, h1e, norb) for m in alpha_dets]
    beta_1b = [_apply_one_body_spin(m, beta_idx, h1e, norb) for m in beta_dets]

    for ia in range(n_a):
        for ib in range(n_b):
            row = ia * n_b + ib
            for ja, coeff in alpha_1b[ia]:
                rows.append(row)
                cols.append(ja * n_b + ib)
                vals.append(coeff)
            for jb, coeff in beta_1b[ib]:
                rows.append(row)
                cols.append(ia * n_b + jb)
                vals.append(coeff)

    nz_indices = np.argwhere(h2e != 0.0)
    for p, q, r, s in nz_indices:
        p_i, q_i, r_i, s_i = int(p), int(q), int(r), int(s)
        val = float(h2e[p_i, q_i, r_i, s_i])
        half_val = 0.5 * val

        # Same-spin (alpha-alpha and beta-beta): a_qacts first, then a_s, then then a†_r, then a†_p.
        for spin_dets, spin_idx, is_alpha in (
            (alpha_dets, alpha_idx, True),
            (beta_dets, beta_idx, False),
        ):
            for i_s, m0 in enumerate(spin_dets):
                step1 = _cre_ann_sign(m0, q_i)
                if step1 is None:
                    continue
                m1, s1 = step1
                step2 = _cre_ann_sign(m1, s_i)
                if step2 is None:
                    continue
                m2, s2 = step2
                if m2 & (1 << r_i):
                    continue
                s3 = -1 if ((m2 & ((1 << r_i) - 1)).bit_count() % 2) else 1
                m3 = m2 | (1 << r_i)
                if m3 & (1 << p_i):
                    continue
                s4 = -1 if ((m3 & ((1 << p_i) - 1)).bit_count() % 2) else 1
                m4 = m3 | (1 << p_i)
                j_s = spin_idx.get(m4)
                if j_s is not None:
                    total_coeff = half_val * s1 * s2 * s3 * s4
                    if is_alpha:
                        for ib in range(n_b):
                            rows.append(i_s * n_b + ib)
                            cols.append(j_s * n_b + ib)
                            vals.append(total_coeff)
                    else:
                        for ia in range(n_a):
                            rows.append(ia * n_b + i_s)
                            cols.append(ia * n_b + j_s)
                            vals.append(total_coeff)

        # Opposite-spin (alpha-beta and beta-alpha)
        for ia, ma0 in enumerate(alpha_dets):
            s_q = _cre_ann_sign(ma0, q_i)
            if s_q is None:
                continue
            ma1, sign_q = s_q
            if ma1 & (1 << p_i):
                continue
            sign_p = -1 if ((ma1 & ((1 << p_i) - 1)).bit_count() % 2) else 1
            ma2 = ma1 | (1 << p_i)
            ja = alpha_idx.get(ma2)
            if ja is None:
                continue

            for ib, mb0 in enumerate(beta_dets):
                c_s = _cre_ann_sign(mb0, s_i)
                if c_s is None:
                    continue
                mb1, sign_s = c_s
                if mb1 & (1 << r_i):
                    continue
                sign_r = -1 if ((mb1 & ((1 << r_i) - 1)).bit_count() % 2) else 1
                mb2 = mb1 | (1 << r_i)
                jb = beta_idx.get(mb2)
                if jb is not None:
                    rows.append(ia * n_b + ib)
                    cols.append(ja * n_b + jb)
                    vals.append(val * sign_q * sign_p * sign_s * sign_r)

    csr = coo_matrix((vals, (rows, cols)), shape=(dim, dim), dtype=np.float64).tocsr()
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

    `num_orbitals` counts spatial orbitals, and energies (`t`, `v`, `u`) are in
    the same units of `t`, `v`, `u`. When `nelec` is `None`, it defaults to
    `(num_orbitals // 2, num_orbitals // 2)` (for odd `num_orbitals`, this
    gives `2 * (num_orbitals // 2)` electrons, not half-filling).
    """
    resolved_nelec = (
        (num_orbitals // 2, num_orbitals // 2) 
        if nelec is None 
        else _validate_nelec(nelec, num_orbitals)
    )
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
