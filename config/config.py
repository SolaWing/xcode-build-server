from functools import cache
import json
import os
import sys
from typing import Optional

from misc import VERSION

def _config_property(name, default=None, doc=None, delete_none=True):
    """
    default only affect getter, not write into data
    """
    def fget(self):
        return self.data.get(name, default)

    def fset(self, value):
        if delete_none and value is None:
            self.data.pop(name, None)
        else:
            self.data[name] = value

    def fdel(self):
        del self.data[name]

    return property(fget, fset, fdel, doc)

class ServerConfig(object):
    """this class control all user config. options:

    kind: xcode|manual  # where to find flags. default: manual
    when kind=xcode:
        workspace: the bind workspace path
        scheme: the bind scheme
        build_root: the build_root find from xcworkspace and scheme
    when kind=manual(or no kind):
        indexStorePath?: the manual parsed index path. may not exists

    user can change scheme by call `xcode-build-server config`,
    or change to manual by call `xcode-build-server parse` directly.

    after config change. server should change to new flags too..

    other config:
    skip_validate_bin: if true, will skip validate bin for background parser
    cache_path: custom cache root directory. fallback to XDG_CACHE_HOME or
        ~/Library/Caches/xcode-build-server when not set.
    """

    # TODO: distinguish configuration and destination #

    default_path = "buildServer.json"

    kind = _config_property("kind", default="manual")
    workspace = _config_property("workspace")
    scheme = _config_property("scheme")
    build_root = _config_property("build_root")
    indexStorePath = _config_property("indexStorePath")

    skip_validate_bin = _config_property("skip_validate_bin")
    cache_path = _config_property("cache_path")

    @cache
    def shared():
        return ServerConfig(ServerConfig.default_path)

    def __init__(self, path):
        self.path = os.path.abspath(path)
        if os.path.exists(path):
            with open(path, "r") as f:
                self.data = json.load(f)
        else:
            self.data = {}

        self.data.update({
            "name": "xcode build server",
            "version": VERSION,
            "bspVersion": "2.2.0",
            "languages": ["c", "cpp", "objective-c", "objective-cpp", "swift"],
            "argv": [sys.argv[0]]
        })

    def save(self):
        tmp_path = self.path + ".tmp"
        with open(tmp_path, "w") as f:
            json.dump(self.data, f, indent="\t")
        os.replace(tmp_path, self.path)


def resolve_cache_root(root_path: str, config: Optional[ServerConfig] = None) -> str:
    """resolve the cache root directory for a project.

    priority (high to low):
        1. XBS_CACHE_PATH environment variable
        2. cache_path key in buildServer.json
        3. XDG_CACHE_HOME environment variable
        4. ~/Library/Caches/xcode-build-server

    :param config: reuse an already loaded ServerConfig to avoid reading
        buildServer.json twice. loaded from root_path when omitted.
    """
    if path := os.environ.get("XBS_CACHE_PATH"):
        return os.path.abspath(os.path.expanduser(path))

    if config is None:
        config = ServerConfig(os.path.join(root_path, "buildServer.json"))
    if path := config.cache_path:
        return os.path.abspath(os.path.expanduser(path))

    xdg_cache_home = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache_home and os.path.isabs(os.path.expanduser(xdg_cache_home)):
        return os.path.join(os.path.expanduser(xdg_cache_home), "xcode-build-server")

    return os.path.expanduser("~/Library/Caches/xcode-build-server")
