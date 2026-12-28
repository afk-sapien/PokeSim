def control_status(kind, reason, *, completed, settled, frames, inputs):
    """``settled`` means a resting interface, with or without completion. ``inputs`` may count waits."""
    return {'kind': kind, 'stop_reason': reason, 'completed': bool(completed),
            'settled': bool(settled), 'frames': frames, 'inputs': inputs}
