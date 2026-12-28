"""A run whose request queue a person edited replays to the same game from its trace."""
from test_goal_catalogue import post_game

# The checkpoint's run heals and fetches the Bicycle before its first draw.
FRAMES = 90000


def hunt(ident, species):
    return {'op': 'add', 'request': {'id': ident, 'kind': 'hunt', 'hours': 2, 'label': f'Hunt {species}', 'target': {
        'species': species, 'success': 'any', 'rating': None, 'place': None, 'method': 'wild'}}}


# The edits, each with the request that must run before a person makes it.
EDITS = ((None, hunt('a', 16)), (None, hunt('b', 19)), ('a', {'op': 'move', 'id': 'b', 'place': 0}),
         ('b', {'op': 'cancel', 'id': 'b'}))


def play(rom, checkpoint, folder, queue=None):
    """Play into a trace in ``folder``, with EDITS or from a ``queue`` script. Returns (trace head, frame, policy
    save, the queue at the end, segment read back)."""
    from pokecore import trace as core

    from pokesim.runtime import trace
    from pokesim.runtime.headless import HeadlessRun
    run = HeadlessRun(rom, checkpoint, seed=7, trace=folder, queue=queue)
    edits = list(EDITS if queue is None else ())
    try:
        end = run.frame + FRAMES
        while run.frame < end:
            now = run.read()
            if edits and edits[0][0] == run.policy.requests.running:
                run.edit_requests(edits.pop(0)[1])
            run.step(now)
        played = run.tracer.recorder.head, run.frame, run.policy.state_dict(), run.policy.requests.queue
        name = run.tracer.name
    finally:
        run.stop()
    return (*played, core.Trace.read(folder / name / trace.SEGMENT))


def logged(segment):
    return [(record['kind'], record['frame'], record.get('digest'), record.get('source'), record.get('payload'))
            for record in segment.records]


def test_a_gen1_run_with_queue_edits_replays_from_its_script(tmp_path):
    from pokesim.runtime import trace
    rom, checkpoint = post_game(1)
    first = play(rom, checkpoint, tmp_path / 'first')
    script = trace.queue_script(first[4])
    assert [change for _, change in script if 'op' in change] == [change for _, change in EDITS]
    again = play(rom, checkpoint, tmp_path / 'again', queue=script)
    assert logged(again[4]) == logged(first[4])
    assert again[:4] == first[:4]
