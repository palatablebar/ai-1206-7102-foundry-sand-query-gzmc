"""Tarjan SCC condensation into canonical DAG and config-hash-bound beam search."""

from __future__ import annotations

from collections import defaultdict

from foundry_sand_query.resin_syngraph.contracts import (
    CycleDetectedError,
    GraphValidationReport,
    RewriteCandidate,
    RewriteTreeResult,
    SccComponent,
    SynEdge,
)


class ResinSyngraphService:
    """Maintains a condensed synonym DAG and performs canary-weighted beam expansion."""

    def __init__(
        self,
        edges: list[SynEdge] | tuple[SynEdge, ...],
        config_hash: str = "seed-init",
        canary_overrides: dict[str, float] | None = None,
        beam_width: int = 6,
        max_depth: int = 4,
        length_penalty: float = 0.12,
    ) -> None:
        self.config_hash = config_hash
        self.beam_width = max(1, beam_width)
        self.max_depth = max(1, max_depth)
        self.length_penalty = max(0.0, length_penalty)
        self._raw_edges: tuple[SynEdge, ...] = tuple(edges)
        self._canary_overrides: dict[str, float] = dict(canary_overrides or {})
        self._cache: dict[tuple[str, tuple[str, ...], bool, int], RewriteTreeResult] = {}
        self.invalidation_count: int = 0
        self._sccs: tuple[SccComponent, ...] = ()
        self._canonical_of: dict[str, str] = {}
        self._dag_adj: dict[str, list[SynEdge]] = {}
        self._rebuild_condensed_dag()

    @classmethod
    def from_raw_rules(
        cls,
        raw_edges: list[dict[str, object]],
        config_hash: str,
        canary_overrides: dict[str, float] | None = None,
        beam_width: int = 6,
        max_depth: int = 4,
        length_penalty: float = 0.12,
    ) -> ResinSyngraphService:
        """Construct service directly from dictionary configuration edge objects."""
        parsed = [
            SynEdge(
                source=str(item["source"]),
                target=str(item["target"]),
                weight=float(item.get("weight", 0.9)),
                edge_type=str(item.get("edge_type", "material_alias")),
                min_refractory_c=int(item.get("min_refractory_c", 1400)),
            )
            for item in raw_edges
        ]
        return cls(
            edges=parsed,
            config_hash=config_hash,
            canary_overrides=canary_overrides,
            beam_width=beam_width,
            max_depth=max_depth,
            length_penalty=length_penalty,
        )

    @staticmethod
    def _tarjan_scc(nodes: list[str], adj: dict[str, list[str]]) -> list[list[str]]:
        index_counter = 0
        indices: dict[str, int] = {}
        lowlink: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        components: list[list[str]] = []

        def strongconnect(node: str) -> None:
            nonlocal index_counter
            indices[node] = index_counter
            lowlink[node] = index_counter
            index_counter += 1
            stack.append(node)
            on_stack.add(node)

            for nxt in adj.get(node, ()):
                if nxt not in indices:
                    strongconnect(nxt)
                    lowlink[node] = min(lowlink[node], lowlink[nxt])
                elif nxt in on_stack:
                    lowlink[node] = min(lowlink[node], indices[nxt])

            if lowlink[node] == indices[node]:
                comp: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.remove(w)
                    comp.append(w)
                    if w == node:
                        break
                components.append(sorted(comp))

        for n in sorted(nodes):
            if n not in indices:
                strongconnect(n)
        return components

    @staticmethod
    def _extract_cycle_witness(members: list[str], adj: dict[str, list[str]]) -> tuple[str, ...]:
        member_set = set(members)
        start = members[0]
        if start in adj.get(start, ()):
            return (start, start)

        visited: dict[str, str | None] = {start: None}
        queue: list[str] = [start]
        while queue:
            cur = queue.pop(0)
            for nxt in adj.get(cur, ()):
                if nxt not in member_set:
                    continue
                if nxt == start:
                    path = [start]
                    back: str | None = cur
                    while back is not None and back != start:
                        path.append(back)
                        back = visited[back]
                    path.append(start)
                    return tuple(reversed(path))
                if nxt not in visited:
                    visited[nxt] = cur
                    queue.append(nxt)
        return tuple(members + [start])

    def _pick_canonical(self, members: list[str], out_degree: dict[str, int]) -> str:
        # Prefer standard sand suffixes, then highest out-degree, then shortest/lexical.
        def rank_key(term: str) -> tuple[int, int, int, str]:
            is_standard = 0 if term.endswith(("砂", "树脂砂")) else 1
            return (is_standard, -out_degree.get(term, 0), len(term), term)

        return min(members, key=rank_key)

    def _rebuild_condensed_dag(self) -> None:
        node_set: set[str] = set()
        raw_adj: dict[str, list[str]] = defaultdict(list)
        out_degree: dict[str, int] = defaultdict(int)
        self_loops: set[str] = set()

        for edge in self._raw_edges:
            node_set.add(edge.source)
            node_set.add(edge.target)
            raw_adj[edge.source].append(edge.target)
            out_degree[edge.source] += 1
            if edge.source == edge.target:
                self_loops.add(edge.source)

        raw_sccs = self._tarjan_scc(sorted(node_set), raw_adj)
        built_sccs: list[SccComponent] = []
        canonical_of: dict[str, str] = {}

        for cid, members in enumerate(raw_sccs):
            is_cyclic = len(members) > 1 or members[0] in self_loops
            canon = self._pick_canonical(members, out_degree)
            built_sccs.append(
                SccComponent(
                    component_id=cid,
                    canonical=canon,
                    members=tuple(members),
                    is_cyclic=is_cyclic,
                )
            )
            for m in members:
                canonical_of[m] = canon

        condensed_best: dict[tuple[str, str], SynEdge] = {}
        for edge in self._raw_edges:
            c_src = canonical_of[edge.source]
            c_dst = canonical_of[edge.target]
            if c_src == c_dst:
                continue
            key = (c_src, c_dst)
            cand_edge = SynEdge(
                source=c_src,
                target=c_dst,
                weight=edge.weight,
                edge_type=edge.edge_type,
                min_refractory_c=edge.min_refractory_c,
            )
            prev = condensed_best.get(key)
            if prev is None or cand_edge.weight > prev.weight:
                condensed_best[key] = cand_edge

        dag_adj: dict[str, list[SynEdge]] = defaultdict(list)
        for edge in condensed_best.values():
            dag_adj[edge.source].append(edge)
        for src in dag_adj:
            dag_adj[src].sort(key=lambda e: (-e.weight, e.target))

        self._sccs = tuple(built_sccs)
        self._canonical_of = canonical_of
        self._dag_adj = dict(dag_adj)

    def validate_graph(self, strict_cycle_check: bool = False) -> GraphValidationReport:
        """Inspect SCCs and verify condensed DAG acyclicity; optionally reject raw cycles."""
        raw_adj: dict[str, list[str]] = defaultdict(list)
        for edge in self._raw_edges:
            raw_adj[edge.source].append(edge.target)

        cycle_paths: list[tuple[str, ...]] = []
        for scc in self._sccs:
            if scc.is_cyclic:
                cycle_paths.append(self._extract_cycle_witness(list(scc.members), raw_adj))

        if strict_cycle_check and cycle_paths:
            raise CycleDetectedError(tuple(cycle_paths))

        dag_nodes = set(self._canonical_of.values())
        dag_adj_names = {
            src: [e.target for e in edges] for src, edges in self._dag_adj.items()
        }
        dag_sccs = self._tarjan_scc(sorted(dag_nodes), dag_adj_names)
        is_dag = all(len(c) == 1 for c in dag_sccs)

        return GraphValidationReport(
            node_count=len(self._canonical_of),
            edge_count=len(self._raw_edges),
            scc_count=len(self._sccs),
            cyclic_scc_count=len(cycle_paths),
            cycle_paths=tuple(cycle_paths),
            dag_edge_count=sum(len(v) for v in self._dag_adj.values()),
            is_acyclic_dag=is_dag,
        )

    def invalidate_cache(
        self,
        new_config_hash: str,
        raw_edges: list[dict[str, object]] | None = None,
        canary_overrides: dict[str, float] | None = None,
    ) -> int:
        """Clear cached rewrites and optionally reload graph edges on dictionary change."""
        cleared = len(self._cache)
        self._cache.clear()
        self.config_hash = new_config_hash
        self.invalidation_count += 1
        if raw_edges is not None:
            self._raw_edges = tuple(
                SynEdge(
                    source=str(item["source"]),
                    target=str(item["target"]),
                    weight=float(item.get("weight", 0.9)),
                    edge_type=str(item.get("edge_type", "material_alias")),
                    min_refractory_c=int(item.get("min_refractory_c", 1400)),
                )
                for item in raw_edges
            )
            self._rebuild_condensed_dag()
        if canary_overrides is not None:
            self._canary_overrides = dict(canary_overrides)
        return cleared

    def expand_terms(
        self,
        terms: list[str] | tuple[str, ...],
        canary_active: bool = False,
        top_k: int = 8,
    ) -> RewriteTreeResult:
        """Run canary-weighted beam search over the condensed synonym DAG."""
        cleaned_terms = tuple(t.strip() for t in terms if t and t.strip())
        cache_key = (self.config_hash, cleaned_terms, canary_active, top_k)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return RewriteTreeResult(
                config_hash=cached.config_hash,
                canary_active=cached.canary_active,
                cache_hit=True,
                candidates=cached.candidates,
                canonical_map=cached.canonical_map,
            )

        canonical_map: dict[str, str] = {}
        collected: dict[str, RewriteCandidate] = {}

        for term in cleaned_terms:
            canon_seed = self._canonical_of.get(term, term)
            canonical_map[term] = canon_seed

            beam: list[tuple[str, tuple[str, ...], float, int, bool]] = [
                (canon_seed, (canon_seed,), 1.0, 1400, False)
            ]
            seed_cand = RewriteCandidate(
                seed_term=term,
                rewritten_term=canon_seed,
                path=(canon_seed,),
                score=1.0,
                min_refractory_c=1400,
                canary_boosted=False,
            )
            prev_best = collected.get(canon_seed)
            if prev_best is None or seed_cand.score > prev_best.score:
                collected[canon_seed] = seed_cand

            for depth in range(1, self.max_depth + 1):
                next_beam: list[tuple[str, tuple[str, ...], float, int, bool]] = []
                for cur_node, path, cur_score, cur_ref, boosted in beam:
                    for edge in self._dag_adj.get(cur_node, ()):
                        if edge.target in path:
                            continue
                        eff_w = edge.weight
                        edge_boosted = boosted
                        if canary_active and edge.edge_key() in self._canary_overrides:
                            eff_w = self._canary_overrides[edge.edge_key()]
                            edge_boosted = True
                        nxt_score = cur_score * eff_w * max(0.35, 1.0 - self.length_penalty * depth)
                        nxt_ref = max(cur_ref, edge.min_refractory_c)
                        nxt_path = path + (edge.target,)
                        next_beam.append((edge.target, nxt_path, nxt_score, nxt_ref, edge_boosted))

                        cand = RewriteCandidate(
                            seed_term=term,
                            rewritten_term=edge.target,
                            path=nxt_path,
                            score=nxt_score,
                            min_refractory_c=nxt_ref,
                            canary_boosted=edge_boosted,
                        )
                        existing = collected.get(edge.target)
                        if existing is None or cand.score > existing.score:
                            collected[edge.target] = cand

                if not next_beam:
                    break
                next_beam.sort(key=lambda item: (-item[2], item[0]))
                beam = next_beam[: self.beam_width]

        ranked = tuple(
            sorted(collected.values(), key=lambda c: (-c.score, len(c.path), c.rewritten_term))[
                : max(1, top_k)
            ]
        )
        result = RewriteTreeResult(
            config_hash=self.config_hash,
            canary_active=canary_active,
            cache_hit=False,
            candidates=ranked,
            canonical_map=canonical_map,
        )
        self._cache[cache_key] = result
        return result
