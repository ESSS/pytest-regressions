Here are the steps on how to make a new release.

#. Create a ``release-VERSION`` branch from ``origin/master``.
#. Update ``CHANGELOG.rst``.
#. Push a branch with the changes.
#. Wait for all builds to pass and at least one approval.
#. Start the ``deploy`` workflow:

   .. code-block:: console

        gh workflow run deploy.yml -R esss/pytest-regressions --ref release-VERSION --field version=VERSION

   The PR will be automatically merged.

After this, the package should be published directly to PyPI. After a few hours, it should be picked up by the conda-forge bot, where one of the maintainers need to merge it so the package can be published (another couple of hours after that).

Updating conda-forge sooner
---------------------------

Optionally, to get the conda-forge update sooner, open an issue on the
`feedstock <https://github.com/conda-forge/pytest-regressions-feedstock/issues/new>`__ with this title:

.. code-block:: text

    @conda-forge-admin, please update version

The bot then opens the update PR. In either case, check whether the recipe's requirements (minimum Python,
``pytest`` and other dependencies) need updating to match ``pyproject.toml`` before merging it.
