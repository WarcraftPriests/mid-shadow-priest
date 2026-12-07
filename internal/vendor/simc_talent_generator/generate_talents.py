# ruff: noqa
import heapq
import itertools
import json

def tokenize(name: str) -> str:
    '''
    Performs a simc-style tokenization on the given string. Converts the string to lowercase,
    replaces spaces with underscores and removes any special characters.

    >>> tokenize('Hello world')
    'hello_world'
    '''
    return ''.join(filter(lambda c: c == '_' or c.isalpha(), name.lower().replace(' ','_')))

class TalentEntry:
    '''
    TalentEntry represents a single entry in a talent node.

    Typically, a talent node contains two entries if it's a choice node and a single
    entry otherwise, although there have been some unusual exceptions.
    '''
    def __init__(self, raw_json, node: 'TalentNode'):
        self.__dict__.update(raw_json)
        self.id: int = raw_json['id']
        self.name: str = raw_json['name']
        self.max_ranks: int = raw_json['maxRanks']
        self.index: int = raw_json['index']
        self.node = node

        # Bookkeeping for requirements
        self.min_assign: int = 0
        self.max_assign: int = self.max_ranks

    def __repr__(self) -> str:
        return f'{self.name} ({self.id})'

    def __eq__(self, other) -> bool:
        return isinstance(other, type(self)) and self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)

class TalentNode:
    '''
    TalentNode represents a single talent node of a talent tree.

    A TalentNode is constructed in three steps:

    a) The __init__ method sets up the relevant attributes using the provided JSON.

    b) The populate_next_1 method filters out links going to invalid nodes, using
       the provided set of all valid nodes.

    c) The populate_next_2 method filters out links going to valid but unpickable nodes,
       uisng the provided set of pickable nodes. It also sets up the set next_same
       (next_diff), which contains links to nodes in the same (different) talent tier.
    '''
    def __init__(self, raw_json):
        self.json = raw_json
        self.id: int = self.json['id']
        self.name: str = self.json['name']
        self.is_free = 'freeNode' in self.json
        self.is_entry = 'entryNode' in self.json
        self.req_points: int = self.json['reqPoints'] if 'reqPoints' in self.json else 0
        self.type: str = self.json['type']
        self.max_ranks: int = self.json['maxRanks'] if 'maxRanks' in self.json else 0
        self.sub_tree: int | None = self.json['subTreeId'] if 'subTreeId' in self.json else None
        # Position in the talent tree UI. Only used to pick a good processing order.
        self.pos: tuple[int, int] = (self.json.get('posY', 0), self.json.get('posX', 0))
        # Some single nodes have additional empty entries, remove them
        self.entries = [TalentEntry(entry, self) for entry in self.json['entries'] if 'id' in entry]
        self.entries.sort(key=lambda e: e.index)

        # Bookkeeping for requirements
        self.min_assign: int = 0
        self.max_assign: int = self.max_ranks
        self.allows_empty = True

        if not self.is_valid():
            return

        if self.type == 'single':
            # If a single node has multiple entries, it seems that the game
            # only lets you pick the first one.
            # TODO: Check if this is still the case
            self.entries = self.entries[:1]
            assert len(self.entries) == 1, 'Single node without entries'
        elif self.type == 'choice':
            assert self.max_ranks == 1, 'Choice node with ranks'
        else:
            assert self.type == 'tiered', 'Unknown node type'

        if self.type == 'tiered':
            assert sum(e.max_ranks for e in self.entries) == self.max_ranks, 'Tiered node with inconsistent ranks'
        else:
            assert all(e.max_ranks == self.max_ranks for e in self.entries), 'Non-tiered node with inconsistent ranks'

    def __repr__(self) -> str:
        return f'{self.name} ({self.id})'

    def __eq__(self, other) -> bool:
        return isinstance(other, type(self)) and self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)

    def is_valid(self) -> bool:
        '''
        Checks if the node is valid. A valid talent node has well-defined max ranks.
        '''
        return self.max_ranks > 0

    def populate_next_1(self, valid_nodes: dict[int, 'TalentNode']) -> None:
        '''
        First stage of link creation: replace ids with actual nodes and remove
        invalid links.
        '''
        next_ids = set(self.json['next'])
        self.next = {valid_nodes[id] for id in next_ids if id in valid_nodes}

    def populate_next_2(self, unpickable: set['TalentNode']) -> None:
        '''
        Second stage of link creation: remove links going to unpickable nodes
        and split links by tier.
        '''
        self.next -= unpickable
        self.next_same = {node for node in self.next if node.req_points == self.req_points}
        self.next_diff = {node for node in self.next if node.req_points != self.req_points}

    def apply_requirements(self, entry_reqs: dict[int, tuple[int, int]],
                           node_reqs: dict[int, tuple[int, int]]) -> None:
        '''
        Apply requirements (as produced by TalentTree._normalize_reqs) to the node
        and its entries. Sets the relevant bookkeeping information and sets
        TalentNode.allows_empty to whether the requirements are compatible with
        an empty assignment.
        '''
        allows_empty = True

        def set_assign(obj: 'TalentEntry | TalentNode',
                       reqs: dict[int, tuple[int, int]]) -> None:
            nonlocal allows_empty
            obj.min_assign = 0
            obj.max_assign = obj.max_ranks
            if obj.id in reqs:
                lo, hi = reqs[obj.id]
                obj.min_assign = max(obj.min_assign, lo)
                obj.max_assign = min(obj.max_assign, hi)
                if not (obj.min_assign <= 0 <= obj.max_assign):
                    allows_empty = False

        set_assign(self, node_reqs)
        for entry in self.entries:
            set_assign(entry, entry_reqs)
        # Node can be skipped if an assignment that allocates no points to
        # it or its entries is valid.
        self.allows_empty = allows_empty

    def generate_assignments(self):
        '''
        Yields all assignments that satisfy the requirements as given
        by TalentNode.apply_requirements. An assignment is given as a tuple
        (count: int, full: bool, choice: bool, change: list[tuple[int, int]]):

        * `count'   the total number of assigned points
        * `full'    whether the node was filled completely
        * `choice'  whether the list represents a choice of point assignment
        * `change'  list of valid ways to assign the points

        If the change list contains no elements, no points need to be changed.
        If choice is True, the change list represents the choices that can be
        made when assigning the points (as opposed to an assignment that changes
        multiple entries at once). As an example, the list

            [(30,1),(40,1)]

        specifies a single point could be assigned either to entry id 30 or
        entry id 40.

        This method should only be used after TalentNode.apply_requirements.
        '''
        for pts in range(self.min_assign, self.max_assign + 1):
            assign: list[tuple[int, int]] = []
            if self.type == 'tiered':
                rem_pts = pts
                valid = True
                for entry in self.entries:
                    entry_pts = min(entry.max_ranks, rem_pts)
                    rem_pts -= entry_pts
                    if not (entry.min_assign <= entry_pts <= entry.max_assign):
                        valid = False
                        break
                    if entry_pts > 0:
                        assign.append((entry.id, entry_pts))
                if valid:
                    yield pts, pts == self.max_ranks, False, assign
            else:
                any_valid = False
                for entry in self.entries:
                    if not (entry.min_assign <= pts <= entry.max_assign):
                        continue
                    if all(e.min_assign <= 0 <= e.max_assign for e in self.entries if e != entry):
                        any_valid = True
                        if pts > 0:
                            assign.append((entry.id, pts))
                if any_valid:
                    yield pts, pts == self.max_ranks, len(assign) > 1 and self.type == 'choice', assign

Assignment = list[tuple[int, int]]
SearchState = tuple[int, int, int, int | None]

class BuildSearch:
    '''
    BuildSearch counts and enumerates the builds of a single talent tree for
    a fixed set of requirements and a fixed number of points.

    The search processes the talent nodes one at a time in a fixed topological
    order (see TalentTree.order). A search state is a tuple

        (ix, unlocked, points, sub_tree)

    * `ix'        index of the next node to be processed
    * `unlocked'  bitmask of nodes (by index) that have a full parent among the
                  already processed nodes; only bits >= ix are ever set
    * `points'    number of points assigned so far
    * `sub_tree'  the sub tree (hero talents) the build is locked into, if any

    The number of ways to complete a build depends only on the state, which
    makes the search a simple dynamic programming problem. Since edges are
    local (they mostly go from one row to the next), the unlocked bitmask only
    ever describes a narrow "frontier" of the tree and the number of distinct
    states stays small.

    Tier gates are checked when crossing into a new tier: the points assigned
    to the previous tiers must reach the gate, unless the build is already
    complete (in which case the remaining tiers stay empty).
    '''
    def __init__(self, tree: 'TalentTree', entry_requirements: dict,
                 node_requirements: dict, points: int):
        entry_reqs, node_reqs = tree._normalize_reqs(None, entry_requirements, node_requirements)
        order = tree.order
        index = {node: ix for ix, node in enumerate(order)}

        self.points = points
        self.size = len(order)
        # For each node: list of (points, full, alternatives), sorted by points.
        # Alternatives are the different (entry id, points) assignments that
        # spend the given number of points, e.g. the two sides of a choice node.
        self.options: list[list[tuple[int, bool, list[Assignment]]]] = []
        self.allows_empty: list[bool] = []
        self.always_open: list[bool] = []
        self.unlocks: list[int] = []
        self.sub_tree: list[int | None] = []
        self.gate: list[int | None] = []
        self.max_rest: list[int] = [0] * (self.size + 1)

        for ix, node in enumerate(order):
            node.apply_requirements(entry_reqs, node_reqs)
            options = []
            for pts, full, is_choice, assign in node.generate_assignments():
                options.append((pts, full, [[a] for a in assign] if is_choice else [assign]))
            self.options.append(options)
            self.allows_empty.append(node.allows_empty)
            self.always_open.append(node in tree.entry)
            self.unlocks.append(sum(1 << index[child] for child in node.next))
            self.sub_tree.append(node.sub_tree)
            starts_tier = ix > 0 and node.req_points != order[ix - 1].req_points
            self.gate.append(node.req_points if starts_tier else None)

        for ix in reversed(range(self.size)):
            best = max((pts for pts, _, _ in self.options[ix]), default=0)
            self.max_rest[ix] = self.max_rest[ix + 1] + best

        self.memo: dict[SearchState, int] = {}

    def _open(self, ix: int, unlocked: int) -> bool:
        '''
        Whether points can be assigned to the node with the given index.
        '''
        return self.always_open[ix] or bool(unlocked >> ix & 1)

    def _successors(self, state: SearchState):
        '''
        Yields (next_state, alternatives) for every way to process the node
        at state[0]. Alternatives of None mark a locked node, which cannot have
        any points and is simply skipped.
        '''
        ix, unlocked, pts, sub = state
        if not self._open(ix, unlocked):
            if self.allows_empty[ix]:
                yield (ix + 1, unlocked, pts, sub), None
            return
        rest = unlocked & ~(1 << ix)
        node_sub = self.sub_tree[ix]
        for extra, full, alts in self.options[ix]:
            new_pts = pts + extra
            if new_pts > self.points:
                break
            new_sub = sub
            if extra > 0 and node_sub is not None:
                if sub is not None and sub != node_sub:
                    # Already locked into another sub tree
                    continue
                new_sub = node_sub
            yield (ix + 1, rest | self.unlocks[ix] if full else rest, new_pts, new_sub), alts

    def count(self, state: SearchState=(0, 0, 0, None)) -> int:
        '''
        Number of ways to complete a build from the given state.
        '''
        result = self.memo.get(state)
        if result is not None:
            return result
        ix, _, pts, _ = state
        if ix == self.size:
            result = 1 if pts == self.points else 0
        elif pts + self.max_rest[ix] < self.points:
            result = 0
        elif (gate := self.gate[ix]) is not None and pts < gate and pts != self.points:
            result = 0
        else:
            result = 0
            for next_state, alts in self._successors(state):
                if (sub_count := self.count(next_state)):
                    result += sub_count * (1 if alts is None else len(alts))
        self.memo[state] = result
        return result

    def _edges(self, state: SearchState) -> list[tuple[Assignment, SearchState | None]]:
        '''
        Lists the ways to continue from the given state that lead to at least one
        build, as (assignment, next_state) pairs. A next_state of None marks a
        finished build. Chains of states with only one way to continue are merged
        into a single edge, so that the enumeration doesn't have to walk them.
        Results are cached.
        '''
        edges = self.edge_memo.get(state)
        if edges is not None:
            return edges
        edges = []
        for next_state, alts in self._successors(state):
            if self.count(next_state) == 0:
                continue
            for alt in [[]] if alts is None else alts:
                if next_state[0] == self.size:
                    edges.append((alt, None))
                    continue
                next_edges = self._edges(next_state)
                if len(next_edges) == 1:
                    tail, tail_state = next_edges[0]
                    edges.append((alt + tail, tail_state))
                else:
                    edges.append((alt, next_state))
        self.edge_memo[state] = edges
        return edges

    # States with at most this many completions have them precomputed
    # by BuildSearch._completions.
    SMALL_COUNT = 256

    def _completions(self, state: SearchState) -> list[dict[int, int]]:
        '''
        Lists all completions of a build from the given state, as dictionaries
        of the entries assigned from this state on. Only meant for states with
        a small count (at most SMALL_COUNT). Results are cached.
        '''
        result = self.completion_memo.get(state)
        if result is not None:
            return result
        result = []
        for assign, next_state in self._edges(state):
            head = dict(assign)
            if next_state is None:
                result.append(head)
            else:
                result.extend(head | tail for tail in self._completions(next_state))
        self.completion_memo[state] = result
        return result

    def builds(self, empty_build: dict[int, int]):
        '''
        Yields all builds, starting from the given empty build. Only states that
        lead to at least one build are ever visited, so the time spent is
        proportional to the number of builds produced.
        '''
        start: SearchState = (0, 0, 0, None)
        if self.count(start) == 0:
            return
        build = dict(empty_build)
        if self.size == 0:
            yield build
            return
        self.edge_memo: dict[SearchState, list[tuple[Assignment, SearchState | None]]] = {}
        self.completion_memo: dict[SearchState, list[dict[int, int]]] = {}
        small = self.SMALL_COUNT
        if self.memo[start] <= small:
            for tail in self._completions(start):
                yield build | tail
            return
        # Iterative depth-first search; applied[k] is the assignment that led
        # from stack level k to stack level k + 1. Once the search reaches
        # a state with only a few completions, they are all produced at once.
        stack = [self._edges(start)]
        positions = [0]
        applied: list[Assignment] = []
        while stack:
            edges = stack[-1]
            pos = positions[-1]
            if pos == len(edges):
                stack.pop()
                positions.pop()
                if applied:
                    for e_id, _ in applied.pop():
                        build[e_id] = 0
                continue
            positions[-1] = pos + 1
            assign, next_state = edges[pos]
            for e_id, e_pts in assign:
                build[e_id] = e_pts
            if next_state is None or self.memo[next_state] <= small:
                if next_state is None:
                    yield build.copy()
                else:
                    for tail in self._completions(next_state):
                        yield build | tail
                for e_id, _ in assign:
                    build[e_id] = 0
            else:
                stack.append(self._edges(next_state))
                positions.append(0)
                applied.append(assign)

class TalentTree:
    '''
    TalentTree represents a single talent tree (class, spec, hero) of
    a particular specialization.

    Several method are parametrized by requirements (generate_builds,
    generate_profiles and count_builds). A requirement specifies how
    many points should be assigned to each talent entry and node. This can
    either be given as a single int (entry/node must be assigned exactly
    that many points) or as a tuple[int, int] (entry/node may be assigned
    any number of points from the specified interval).

    The talent entry/node can be given either by using its id or
    TalentEntry/TalentNode directly. Although entry and node ids currently don't
    collide, there's no guarantee that it won't happen in the future and for
    that reason, the requirements are split in two.

    a) entry_requirements is a dictionary representing the talent entry requirements

    b) node_requirements is a dictionary representing the talent node requirements

    Suppose that a talent with id 1 contains two entires with ids 2 and 3. Forcing
    both entries to have zero points can be done in the following ways:

    >>> tree = TalentTree(...)
    >>> tree.count_builds(entry_requirements={2:0, 3:0})
    ...
    >>> tree.count_builds(node_requirements={1:0})
    ...

    If we want the talent node to be assigned a single point but we don't care about
    which talent entry is selected:

    >>> tree.count_builds(node_requirements={1:1})
    ...
    '''
    def __init__(self, tree_type: str, raw_json):
        # Make sure we can treat ids as actual ids.
        is_unique = lambda vals: len(vals) == len(set(vals))
        assert is_unique([node['id'] for node in raw_json if 'id' in node]), 'Node id not unique'
        assert is_unique([entry['id'] for node in raw_json if 'id' in node
                          for entry in node['entries'] if 'id' in entry]), 'Entry id not unique'

        self.tree_type = tree_type
        self.nodes = {talent.id:talent for node in raw_json if (talent := TalentNode(node)).is_valid()}
        for node in self.nodes.values():
            node.populate_next_1(self.nodes)

        self.free = {node for node in self.nodes.values() if node.is_free}
        # Entry nodes can be either defined explicitly
        self.entry = {node for node in self.nodes.values() if node.is_entry}
        # or be a neighbor to a free node
        self.entry |= {n_node for node in self.free for n_node in node.next}
        # but not a free node itself.
        self.entry -= self.free

        for node in self.nodes.values():
            node.populate_next_2(self.free)

        # Pickable nodes by tier
        self.tiers: dict[int, set['TalentNode']] = {}
        for node in self.nodes.values():
            if node.is_free:
                continue
            req = node.req_points
            if req in self.tiers:
                self.tiers[req].add(node)
            else:
                self.tiers[req] = {node}

        self.gates = sorted(self.tiers.keys())
        assert len(self.gates) > 0 and self.gates[0] == 0, 'Initial tier requires non-zero points'

        # A final sanity check that links don't skip an entire tier
        for node in self.nodes.values():
            ix_1 = self.gates.index(node.req_points)
            for n_node in node.next_diff:
                ix_2 = self.gates.index(n_node.req_points)
                assert ix_2 == ix_1 + 1, 'Link going across multiple tiers'

        # Order in which BuildSearch processes the nodes
        self.order = self._processing_order()

    def __repr__(self) -> str:
        return str(set(self.nodes.values()))

    def all_nodes(self, tier: int | None=None) -> set[TalentNode]:
        '''
        Retrieves the set of all pickable talent nodes in the given tier, or
        the entire tree if the tier isn't specified.
        '''
        return {node for tier in self.tiers.values() for node in tier} if tier is None else self.tiers[tier]

    def all_node_ids(self, tier: int | None=None) -> set[int]:
        '''
        Retrieves the set of all pickable talent node ids in the given tier, or
        the entire tree if the tier isn't specified.
        '''
        return {node.id for node in self.all_nodes(tier)}

    def all_entries(self, tier: int | None=None) -> set[TalentEntry]:
        '''
        Retrieves the set of all talent entries of pickable talent nodes in the
        given tier, or the entire tree if the tier isn't specified.
        '''
        return {entry for node in self.all_nodes(tier) for entry in node.entries}

    def all_entry_ids(self, tier: int | None=None) -> set[int]:
        '''
        Retrieves the set of all talent entry ids of pickable talent nodes in the
        given tier, or the entire tree if the tier isn't specified.
        '''
        return {entry.id for entry in self.all_entries(tier)}

    def ordered_entry_ids(self) -> list[int]:
        '''
        Returns a list of all talent entry ids in a specific, unchanging order.
        Used for profile generation.
        '''
        return sorted(self.all_entry_ids())

    def _normalize_reqs(self, tier: int | None, entries: dict, nodes: dict) -> \
            tuple[dict[int, tuple[int, int]], dict[int, tuple[int, int]]]:
        '''
        Converts talent entry and node requirements (as described by TalentTree)
        into a representation used by BuildSearch. In particular, BuildSearch
        expects talent entry requirements to have the type dict[int, tuple[int, int]]
        and talent node requirements dict[int, tuple[int, int]]. Also filters out
        requirements which are not relevant to the given talent tree tier.

        A single int requirement v is turned into a tuple (v, v). Talent entries and
        nodes are turned into their ids.

        Returns a tuple containing the new entry requirements and the new node
        requirements, in this order.
        '''
        entry_ids = self.all_entry_ids(tier)
        node_ids = self.all_node_ids(tier)

        split = lambda v: (v, v) if isinstance(v, int) else v
        toid = lambda v: v if isinstance(v, int) else v.id
        # Restrict requirements only to the tier we're interested in and set up intervals
        # for single-digit requirements.
        return {toid(e):split(v) for e, v in entries.items() if toid(e) in entry_ids}, \
               {toid(n):split(v) for n, v in nodes.items() if toid(n) in node_ids}

    def _processing_order(self) -> list[TalentNode]:
        '''
        Orders all pickable nodes for BuildSearch: tier by tier, and within each
        tier topologically, breaking ties by the position in the tree (row by row).
        Processing rows in order keeps the set of "open" nodes that the search has
        to remember small.
        '''
        order: list[TalentNode] = []
        for gate in self.gates:
            tier = self.tiers[gate]
            in_degree = {node: 0 for node in tier}
            for node in tier:
                for child in node.next_same:
                    in_degree[child] += 1
            ready = [(node.pos, node.id, node) for node in tier if in_degree[node] == 0]
            heapq.heapify(ready)
            while ready:
                *_, node = heapq.heappop(ready)
                order.append(node)
                for child in node.next_same:
                    in_degree[child] -= 1
                    if in_degree[child] == 0:
                        heapq.heappush(ready, (child.pos, child.id, child))
        assert len(order) == len(self.all_nodes()), 'Cycle in talent tree'
        return order

    def default_points(self) -> int:
        '''
        Number of available talent points that can be used at the max level.
        '''
        return 13 if self.tree_type == 'hero' else 34

    def _build_search(self, entry_requirements: dict, node_requirements: dict,
                      points: int | None) -> BuildSearch:
        '''
        Sets up a BuildSearch for the given requirements and number of points.
        '''
        if points is None:
            points = self.default_points()
        return BuildSearch(self, entry_requirements, node_requirements, points)

    def generate_builds(self, entry_requirements: dict={}, node_requirements: dict={},
                        points: int | None=None):
        '''
        Yields all valid talent builds given the talent entry/node requirements
        and the number of points to spend. If not provided, uses the default number
        of points as specified by default_points.

        See TalentTree for the description of requirements.
        '''
        search = self._build_search(entry_requirements, node_requirements, points)
        yield from search.builds({e_id:0 for e_id in self.all_entry_ids()})

    def generate_profiles(self, entry_requirements: dict={}, node_requirements: dict={},
                          points: int | None=None, profileset: bool=True) -> 'ProfileGenerator':
        '''
        Yields all valid talent builds through the profile generator object.
        See generate_builds and ProfileGenerator for more details.
        '''
        return ProfileGenerator(self.generate_builds(entry_requirements, node_requirements, points),
                                self, profileset)

    def count_builds(self, entry_requirements: dict={}, node_requirements: dict={},
                     points : int | None=None) -> int:
        '''
        Returns the number of all valid talent builds given the talent entry/node
        requirements and the number of points to spend. If not provided, uses the
        default number of points as specified by default_points.

        See TalentTree for the description of requirements.

        count_builds(*args) is equivalent to sum(1 for _ in generate_builds(*args)),
        but much faster.
        '''
        return self._build_search(entry_requirements, node_requirements, points).count()
    def encode_profile(self, build: dict[int, int]) -> tuple[str, str]:
        '''
        Encodes a build into a name and a relevant simc option.
        Returns both as a tuple of strings.

        This is similar to ProfileGenerator.fill_blueprint, but
        more flexible (though not as optimized).
        '''
        ordered = [(e_id, build[e_id]) for e_id in self.ordered_entry_ids()]
        assert all(0 <= pts <= 9 for _, pts in ordered), 'Too many digits for the profile name'
        opt_name = self.tree_type + '_talents='
        return ''.join(f'{pts}' for _, pts in ordered), \
               opt_name + '/'.join(f'{e_id}:{pts}' for e_id, pts in ordered)

    def decode_profile(self, name: str) -> dict[TalentEntry, int]:
        '''
        Decodes a profile name back into a (human readable) mapping
        from entries to spent points.
        '''
        to_entry = {e.id:e for e in self.all_entries()}
        ordered = self.ordered_entry_ids()
        assert len(name) == len(ordered), 'Invalid profile name length'
        return {to_entry[e_id]:v for e_id, v in zip(ordered, map(int, name))}

    def tokenized_names(self, apex: bool=True) -> dict[str, TalentEntry]:
        '''
        Returns a mapping from tokenized entry names to the actual entries.

        Name collisions are resolved by appending an underscore and an index to
        the tokenized entry name.

        If apex is true, also attempts to find the apex talent and potentially
        add 'apex_1' through 'apex_3' to the resulting dictionary.
        '''
        result: dict[str, TalentEntry] = {}
        entries = sorted(self.all_entries(), key=lambda e: (tokenize(e.name), e.node.id, e.index))
        for name, iter in itertools.groupby(entries, key=lambda e: tokenize(e.name)):
            assert name, 'Empty entry name'
            group = list(iter)
            if len(group) == 1:
                result[name] = group[0]
            else:
                for i, entry in enumerate(group):
                    result[f'{name}_{i + 1}'] = entry
        # Try to find the apex talents
        if apex and self.tree_type == 'spec':
            assert 20 in self.tiers, 'Spec with nonstandard last gate'
            candidates = self.entry & self.tiers[20]
            assert len(candidates) == 1, 'More than one apex candidate'
            node = list(candidates)[0]
            assert len(node.entries) == 3, 'Apex with nonstandard entries'
            for i in range(3):
                result[f'apex_{i + 1}'] = node.entries[i]

        return result

    def populate_globals(self, apex: bool=True) -> None:
        '''
        USE CAREFULLY! This method modifies the global environment.

        Creates global variables corresponding to the tokenized names
        from the tokenized_names method. While the risk of name conflicts
        is low (talent names are fairly specific), it is not zero.

        This method is here mainly for user convenience in the interactive
        environment, allowing to specify the entry requirements fairly
        easily. While a similar effect could be accomplished with keyword
        args, the main benefit of this approach is a working autocomplete.
        '''
        globals().update(self.tokenized_names(apex))

class Specialization:
    '''
    Represents a single specialization with its three talent trees:
    class_ tree, spec tree and hero tree.

    Some convenience methods are provided that simply call the relevant
    methods of TalentTree.
    '''
    def __init__(self, tree):
        self.class_ = TalentTree('class', tree['classNodes'])
        self.spec   = TalentTree('spec',  tree['specNodes'])
        self.hero   = TalentTree('hero',  tree['heroNodes'])

    def generate_all_builds(self, entry_requirements: dict={},
                            node_requirements: dict={}):
        '''
        See TalentTree.generate_builds
        '''
        for class_build in self.class_.generate_builds(entry_requirements, node_requirements):
            for spec_build in self.spec.generate_builds(entry_requirements, node_requirements):
                for hero_build in self.hero.generate_builds(entry_requirements, node_requirements):
                    yield {'class': class_build, 'spec': spec_build, 'hero': hero_build}

    def count_all_builds(self, entry_requirements: dict={},
                         node_requirements: dict={}) -> int:
        '''
        See TalentTree.count_builds
        '''
        class_count = self.class_.count_builds(entry_requirements, node_requirements)
        spec_count = self.spec.count_builds(entry_requirements, node_requirements)
        hero_count = self.hero.count_builds(entry_requirements, node_requirements)
        return class_count * spec_count * hero_count

    def encode_profile(self, build: dict[str, dict[int, int]]) -> \
            tuple[tuple[str, str, str], ...]:
        '''
        See TalentTree.encode_profile
        '''
        return tuple(zip(self.class_.encode_profile(build['class']),
                         self.spec.encode_profile(build['spec']),
                         self.hero.encode_profile(build['hero'])))

    def all_tokenized_names(self, apex: bool=True) -> dict[str, TalentEntry]:
        '''
        See TalentTree.tokenized_names
        '''
        return self.class_.tokenized_names(apex) \
             | self.spec.tokenized_names(apex) \
             | self.hero.tokenized_names(apex)

    def populate_globals(self, apex: bool=True) -> None:
        '''
        USE CAREFULLY! This method modifies the global environment.

        See TalentTree.populate_globals
        '''
        globals().update(self.all_tokenized_names(apex))

class TalentJSON:
    '''
    TalentJSON represents the parsed talent trees for all classes
    and specializations.

    For user convenience, the object contains attributes derived from
    the tokenized class and spec names, allowing easy access.

    >>> t = TalentJSON(...)
    >>> t.mage.frost.spec.count_builds()
    ...
    '''
    class Helper:
        pass

    @classmethod
    def from_file(cls, path: str='talents.json'):
        '''
        Opens and parses talent trees in the file specified by path.
        '''
        with open(path, 'r') as f:
            return cls(json.load(f))

    def __init__(self, raw_json):
        '''
        Parses talent trees in the given JSON.
        '''
        key = lambda tree: (tree['className'], tree['specName'])
        self.table = {key(tree):Specialization(tree) for tree in raw_json}
        # Set up additional attributes for user convenience
        for (class_, spec), val in self.table.items():
            class_attr = tokenize(class_)
            class_helper = getattr(self, class_attr, self.Helper())
            setattr(self, class_attr, class_helper)

            spec_attr = tokenize(spec)
            spec_helper = getattr(class_helper, spec_attr, val)
            setattr(class_helper, spec_attr, spec_helper)

class ProfileGenerator:
    '''
    ProfileGenerator servers to turn the talent builds provided by
    TalentTree into profiles (copies or profilesets) in the simc format
    that can be written to a file.
    '''
    def __init__(self, generator, tree: TalentTree, profileset: bool=True):
        self.generator = generator
        self.tree = tree
        self.profileset = profileset
        self.entry_ids = self.tree.ordered_entry_ids()
        self.build_blueprint()

    def build_blueprint(self) -> None:
        '''
        Creates a profile bytearray with the correct format and node ids,
        but with no actual assigned points.

        For each entry id, it stores the index of the corresponding byte in
        the bytearray in the talent_ixs array.

        Length of the profile name is given by the number of entry ids and
        it starts at the index specified by name_ix.

        As an example, consider a profileset with 3 entry ids:

                   0 2                0   1   2
                   v v                v   v   v
        profileset.000=spec_talents=1:0/2:0/3:0
                    ^
                    1

        For the i-th entry id, the name byte is given by name_ix + i. The count
        byte is given by talent_ixs[i].
        '''
        blueprint = bytearray()
        blueprint += b'profileset.' if self.profileset else b'copy='
        self.name_ix = len(blueprint)
        blueprint += b'0' * len(self.entry_ids)
        blueprint += b'=' if self.profileset else b'\n'
        blueprint += bytes(self.tree.tree_type, encoding='utf-8') + b'_talents='
        talent_ixs = []
        for e_id in self.entry_ids:
            blueprint += bytes(str(e_id), encoding='utf-8') + b':'
            talent_ixs.append(len(blueprint))
            blueprint += b'0/'
        blueprint[-1] = ord('\n')
        self.blueprint = blueprint
        self.talent_ixs = talent_ixs

    def fill_blueprint(self, build: dict[int, int]) -> bytearray:
        '''
        Fills the marked positions in the profile blueprint as specified
        by the build. See build_blueprint for more details.

        Returns a copy of the filled blueprint.
        '''
        for offset, e_id in enumerate(self.entry_ids):
            value = build[e_id]
            assert 0 <= value < 10, 'Too many digits for the blueprint'
            byte = ord('0') + value
            self.blueprint[self.name_ix + offset] = byte
            self.blueprint[self.talent_ixs[offset]] = byte
        # TODO: Copy shouldn't be necessary
        return self.blueprint.copy()

    def items(self):
        '''
        Yields all profile bytearrays.
        '''
        yield from map(self.fill_blueprint, self.generator)

    def to_file(self, filename: str, split: int | None=None, limit: int=100000) -> bool:
        '''
        Writes all profiles to a file given by filename.

        If split is specified, the profiles are written to multiple files, each
        containing no more than split profiles. This can be useful for example
        for Raidbots, which only allows 6399 profiles in a single sim.
        The file names are dervied from filename and a numeric suffix.

        The limit parameter stops the generation after that many profiles have
        been generated.

        Returns whether the limit was reached.
        '''
        file_count = 0
        file = None
        limit_reached = False
        for ix, bytes in enumerate(self.items()):
            if ix >= limit:
                limit_reached = True
                break
            if file is None or (split is not None and ix % split == 0):
                if file:
                    file.close()
                file_count += 1
                file = open(f'{filename}{file_count}.txt', 'wb')
            file.write(bytes)
        if file:
            file.close()
        return limit_reached

if __name__ == '__main__':
    talents = TalentJSON.from_file()
