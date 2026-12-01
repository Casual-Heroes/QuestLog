"""Resolve native catalog links without importing unrelated website routes."""
from django.urls import reverse


def route(name, *, args=None):
    if name == 'questlog_web_soulslike_builder' and args is None:
        # Shared planner route. Its game query is supplied by the caller.
        return '/soulslike/builder/'
    return reverse(name, urlconf='app.elden_ring_convergence.urls', args=args)
