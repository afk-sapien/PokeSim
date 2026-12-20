"""Separate bounded preparation from productive training time, in game frames."""

TRAINING_BUDGET = 180000
TRAINING_LIMIT = 360000
PROJECT_LIMIT = 540000
TRAINING_EXTENSION = 18000
TRAINING_IDLE = 7200
PREPARATION_BUDGET = 36000
PREPARATION_IDLE = 18000


def session(project):
    clock = project.setdefault('training_session', {
        'phase': 'preparation', 'preparation_frames': 0, 'preparation_idle': 0,
        'preparation_since_gain': 0,
        'active_frames': 0, 'active_idle': 0, 'routes': {},
    })
    clock.setdefault('preparation_since_gain', clock['preparation_frames'])
    return clock


def observe(project, delta, remaining, active, gained=False, arrived=False):
    clock = session(project)
    clock['phase'] = 'training' if active else 'preparation'
    if active:
        clock['active_frames'] += delta
        clock['active_idle'] += delta
        remaining -= delta
    else:
        clock['preparation_frames'] += delta
        clock['preparation_since_gain'] += delta
        clock['preparation_idle'] += delta
    if arrived:
        clock['preparation_idle'] = 0
    if gained:
        clock['active_idle'] = clock['preparation_idle'] = 0
        clock['preparation_since_gain'] = 0
        clock['routes'].clear()
        remaining = max(remaining, TRAINING_EXTENSION)
    remaining = min(remaining, max(0, TRAINING_LIMIT - clock['active_frames']))
    reason = None
    if clock['active_frames'] + clock['preparation_frames'] >= PROJECT_LIMIT:
        reason = 'Training project time limit reached'
    elif clock['preparation_since_gain'] >= PREPARATION_BUDGET:
        reason = 'Training preparation budget reached'
    elif not active and clock['preparation_idle'] >= PREPARATION_IDLE:
        reason = 'No training preparation progress in five game minutes'
    elif active and clock['active_idle'] >= TRAINING_IDLE:
        reason = 'No trainee experience gain in two game minutes'
    elif clock['active_frames'] >= TRAINING_LIMIT:
        reason = 'Training session limit reached'
    return remaining, reason


def route_progress(project, goal, endpoint, distance):
    """Credit strictly shorter routes, never coordinate changes or repeated replans."""
    if not project or project['method'] != 'train':
        return
    clock = session(project)
    if clock['phase'] != 'preparation':
        return
    key = ':'.join(str(value) for value in (goal, *endpoint))
    routes = clock['routes']
    previous = routes.get(key)
    if previous is not None and distance < previous:
        clock['preparation_idle'] = 0
    if previous is not None or len(routes) < 16:
        routes[key] = min(distance, previous) if previous is not None else distance


def trainee_slot(project, snapshot):
    """The party slot of the Pokémon the training project raises, or an evolve project trains toward its
    evolution's level (trainee_level), for the pages, or None: no training runs, the trainee waits in the PC or
    two held copies match. It matches as Collection.trainee does, without that answer's shared cache, since the
    web thread asks while the game thread plays."""
    if not trains(project) or snapshot is None:
        return None
    from .collection import Collection
    if not project.get('trainee_key'):
        return Collection.trainee(snapshot, project)
    matches = Collection._partner_matches(snapshot, project)
    return matches[0].get('party_index') if len(matches) == 1 else None


def trains(project):
    """Whether ``project`` raises a Pokémon's level: a training project, or an evolve project whose evolution
    comes at a level (kinds.Evolve trains toward it)."""
    project = project or {}
    return project.get('method') == 'train' or (
        project.get('method') == 'evolve' and (project.get('evolution') or {}).get('method') == 'level')


def trainee_level(project):
    """The level the trainee of ``project`` (trains) is raised to, or None: a training project's target or the
    level an evolve project's evolution comes at."""
    if not trains(project):
        return None
    return project['evolution'].get('requirement') if project['method'] == 'evolve' else project.get('target_level')


def details(project, remaining):
    if not project or project['method'] != 'train':
        return None
    clock = session(project)
    return {'phase': clock['phase'], 'active_seconds': clock['active_frames'] // 60,
            'preparation_seconds': clock['preparation_frames'] // 60,
            'preparation_remaining_seconds': max(0, PREPARATION_BUDGET - clock['preparation_since_gain']) // 60,
            'remaining_seconds': max(0, remaining) // 60}
