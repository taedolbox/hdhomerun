# -*- coding: utf-8 -*-
"""Plex DVR compatibility endpoints.

The upstream HDHomerun plugin exposes ``/proxy/discover.json``,
``/proxy/lineup_status.json`` and ``/proxy/lineup.json``.  Plex registers a
tuner from those three documents, so keep the shapes identical while reading
the channel list from this plugin's own database.
"""
from __future__ import annotations

from flask import jsonify, redirect, request

from .setup import P, logger

_COMPAT_PREFIX = '/hdhomerun'
_OWN_PREFIX = '/hdhomerun_ff'


def _register_compat_routes():
    try:
        from framework import F as _F

        @_F.app.route(f'{_COMPAT_PREFIX}/api/<path:sub>', methods=['GET', 'POST', 'HEAD'])
        def _hdhomerun_compat_api(sub):
            qs = request.query_string.decode()
            loc = f'{_OWN_PREFIX}/api/{sub}' + (f'?{qs}' if qs else '')
            return redirect(loc, code=307)

        @_F.app.route(f'{_COMPAT_PREFIX}/proxy/<sub>', methods=['GET', 'POST'])
        def _hdhomerun_compat_proxy(sub):
            qs = request.query_string.decode()
            loc = f'{_OWN_PREFIX}/proxy/{sub}' + (f'?{qs}' if qs else '')
            return redirect(loc, code=307)

    except Exception as _e:
        logger.warning('[hdhomerun_ff] compat routes not registered: %s', _e)


_register_compat_routes()


def _setting(key, default=''):
    try:
        return str(P.ModelSetting.get(key) or default)
    except Exception:
        return default


def _origin():
    try:
        from framework import F
        value = str(F.SystemModelSetting.get('ddns') or '').strip().rstrip('/')
    except Exception:
        value = ''
    return value or request.host_url.rstrip('/')


def _device_id():
    text = ''.join(char for char in _setting('basic_hdhomerun_device_id') if char.isalnum()).upper()
    return text[-8:] if len(text) >= 8 else '104E8010'


def _tuner_count():
    try:
        from .mod_basic import _store
        device = _store().device_profile(_setting('basic_hdhomerun_device_id'))
        return int((device.get('discovery') or {}).get('tuner_count') or 0) or 4
    except Exception:
        return 4


def lineup_entries(channels):
    """Plex expects GuideNumber/GuideName/URL; skip rows without a stream."""
    entries = []
    for channel in channels:
        url = str(channel.get('source_url') or '').strip()
        if not url.startswith(('http://', 'https://')):
            continue
        number = str(channel.get('guide_number') or '').strip()
        name = str(channel.get('name') or channel.get('broadcast_name') or number).strip()
        if not number:
            number = name
        if not name:
            continue
        entries.append({'GuideNumber': number, 'GuideName': name, 'URL': url})
    return entries


@P.blueprint.route('/proxy/<sub>', methods=['GET', 'POST'])
def proxy(sub):
    try:
        if sub == 'discover.json':
            base = _origin()
            return jsonify({
                'FriendlyName': 'HDHomeRun CONNECT',
                'ModelNumber': 'HDHR4-2US',
                'FirmwareName': 'hdhomerun4_atsc',
                'FirmwareVersion': '20190621',
                'DeviceID': _device_id(),
                'DeviceAuth': 'taedolbox-hdhomerun-ff',
                'BaseURL': f'{base}/hdhomerun/proxy',
                'LineupURL': f'{base}/hdhomerun/proxy/lineup.json',
                'TunerCount': _tuner_count(),
            })
        if sub == 'lineup_status.json':
            return jsonify({
                'ScanInProgress': 0,
                'ScanPossible': 1,
                'Source': 'Cable',
                'SourceList': ['Antenna', 'Cable'],
            })
        if sub == 'lineup.json':
            from .mod_basic import _playlist_channels
            return jsonify(lineup_entries(_playlist_channels()))
        return jsonify({'error': 'not found'}), 404
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception('[hdhomerun_ff] Plex proxy failed: %s', exc)
        return jsonify({'error': 'proxy error'}), 500
