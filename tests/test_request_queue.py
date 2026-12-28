import json
from dataclasses import replace

import pytest

from pokesim.planning import queue as q


def hunt(ident='a', species=25, **fields):
    return q.Request(ident, q.HUNT, {'species': species, 'success': q.SHINY, 'rating': None, 'place': None,
                                     'method': q.WILD}, **fields)


def train(ident='t', key='k1', **fields):
    return q.Request(ident, q.TRAIN, {'key': key, 'level': 50, 'evolve': True}, **fields)


def filled(*rows):
    queue = q.Queue()
    for row in rows:
        queue = q.add(queue, row)
    return queue


def ids(queue):
    return [row.id for row in queue.requests]


def test_a_saved_queue_reads_back_the_same():
    queue = q.end(filled(hunt(encounters=300), train()), 't', q.DONE, 90)
    assert q.Queue.from_dict(json.loads(json.dumps(queue.to_dict()))) == queue
    assert q.Queue.from_dict(None) == q.Queue()


def test_edits_keep_the_order_and_count_the_version():
    queue = filled(hunt('a', 1), hunt('b', 2), hunt('c', 3))
    assert ids(queue) == ['a', 'b', 'c'] and queue.version == 3
    assert ids(q.move(queue, 'c', 0)) == ['c', 'a', 'b']
    assert ids(q.move(queue, 'a', 99)) == ['b', 'c', 'a']
    assert q.move(queue, 'a', 1).version == 4


def test_an_edit_of_an_older_queue_is_refused_and_play_makes_none_stale():
    queue = filled(hunt('a', 1), hunt('b', 2))
    with pytest.raises(q.Stale):
        q.move(queue, 'a', 1, version=1)
    played = q.charge(queue, 'a', 600, 1)
    assert ids(q.move(played, 'a', 1, version=2)) == ['b', 'a']


def test_the_same_request_twice_and_one_past_the_limit_are_refused():
    queue = filled(*(hunt(str(n), n) for n in range(q.LIMIT)))
    with pytest.raises(ValueError, match='Already'):
        q.add(queue, hunt('x', 3))
    with pytest.raises(ValueError, match='20 requests'):
        q.add(queue, hunt('x', 99))


def test_one_pokemon_can_be_trained_and_evolved_but_each_once():
    evolve = q.Request('e', q.EVOLVE, {'key': 'k1', 'into': 26, 'item': 32})
    queue = filled(train(), evolve)
    assert queue.keys == ('k1', 'k1')
    with pytest.raises(ValueError, match='Already'):
        q.add(queue, replace(evolve, id='f', target={**evolve.target, 'into': 27}))


@pytest.mark.parametrize('frames, seen, out', [(q.HOUR - 1, 9, False), (q.HOUR, 0, True), (0, 10, True)])
def test_the_first_limit_reached_ends_it(frames, seen, out):
    queue = q.charge(filled(hunt(hours=1, encounters=10)), 'a', frames, seen)
    assert queue.requests[0].out is out


def test_what_ended_is_listed_newest_first_and_only_the_last_ten():
    queue = filled(*(hunt(str(n), n) for n in range(12)))
    for n in range(12):
        queue = q.end(queue, str(n), q.SPENT, n)
    assert [row.request.id for row in queue.ended] == [str(n) for n in range(11, 1, -1)]


def test_a_reload_to_before_it_was_done_brings_it_back_to_its_place_with_what_it_spent():
    queue = q.charge(filled(hunt('a', 1), hunt('b', 2), hunt('c', 3)), 'b', 500, 4)
    queue = q.end(queue, 'b', q.DONE, 1000)
    assert q.rewound(queue, 1000) == queue
    back = q.rewound(queue, 900)
    assert ids(back) == ['a', 'b', 'c'] and not back.ended
    assert (back.requests[1].spent, back.requests[1].seen) == (500, 4)


def test_a_reload_brings_back_no_limit_no_cancel_and_nothing_of_a_former_game():
    queue = filled(hunt('a', 1), hunt('b', 2), hunt('c', 3))
    queue = q.cancel(q.end(queue, 'a', q.SPENT, 1000), 'b', 1000)
    assert q.rewound(queue, 900) == queue
    done = q.settled(q.end(queue, 'c', q.DONE, 5000))
    assert ids(done) == [] and [row.request.id for row in done.ended] == ['c', 'b', 'a']
    assert q.rewound(done, 0) == done


def test_a_reload_does_not_bring_back_what_was_asked_for_again():
    queue = q.add(q.end(filled(hunt('a', 1)), 'a', q.DONE, 1000), hunt('b', 1))
    assert q.rewound(queue, 900) == queue


def test_no_hours_means_no_limit():
    queue = q.charge(filled(hunt(hours=None), hunt('b', 2, hours=None, encounters=3)), 'a', 10 ** 9, 10 ** 6)
    assert not queue.requests[0].out and not queue.requests[1].out
    assert q.charge(queue, 'b', seen=3).requests[1].out
    assert q.Queue.from_dict(queue.to_dict()) == queue
