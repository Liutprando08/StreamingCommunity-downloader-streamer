"""Pinned OpenSSL 1.1.1w python-for-android recipe (reference only).

This file is *not* picked up by python-for-android: recipes are only loaded
from the ``recipes/`` directory.  It is kept as a reference for builds that
cannot use OpenSSL 3.  The supported build path is ``android/build_apk.sh``,
which points pkg-config at an OpenSSL 3 installation instead.
"""

from pythonforandroid.recipes.openssl import OpenSSLRecipe


class OpenSSLRecipePinned(OpenSSLRecipe):
    version = "1.1.1w"
    sha512sum = "b4c625fe56a4e690b57b6a011a225ad0cb3af54bd8fb67af77b5eceac55cc7191291d96a660c5b568a08a2fbf62b4612818e7cca1bb95b2b6b4fc649b0552b6d"

    def get_recipe_env(self, arch=None, **kwargs):
        env = super().get_recipe_env(arch, **kwargs)
        env["ANDROID_NDK_HOME"] = self.ctx.ndk_dir
        return env


recipe = OpenSSLRecipePinned()
