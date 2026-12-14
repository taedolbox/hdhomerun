# -*- coding: utf-8 -*-
import traceback

from .setup import P, logger

try:
    from .mod_basic import ModuleBasic

    P.set_module_list([ModuleBasic])
    logger.info('[hdhomerun] plugin module loaded')
except Exception as exc:  # pragma: no cover - exercised by FF at startup
    logger.error('[hdhomerun] startup failed: %s', exc)
    logger.error(traceback.format_exc())

try:
    # Registers the Plex DVR compatibility endpoints (/proxy/...).
    from . import route  # noqa: F401
except Exception as exc:  # pragma: no cover - optional compatibility layer
    logger.error('[hdhomerun] Plex proxy route failed: %s', exc)
    logger.error(traceback.format_exc())
