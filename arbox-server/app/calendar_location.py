"""Owner-selected studio address, independent of upstream booking identity."""


def location(settings, identity, studio_id, *, personal=True):
    address = getattr(settings, 'calendar_address', lambda _: '')(studio_id) if personal else ''
    return ', '.join(v for v in (identity.get('studio_name'), address or identity.get('address')) if v)


async def view(state):
    identity = await state.store.get_meta('identity') or {}
    studio = state.syncer.box_id
    return {'studio_id': studio, 'studio_name': identity.get('studio_name') or state.syncer.studio_name,
            'address': state.settings.calendar_address(studio),
            'original_address': identity.get('address') or '',
            'location': location(state.settings, identity, studio)}
