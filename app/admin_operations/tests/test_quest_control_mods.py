import asyncio
import io
import json
import zipfile
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from app.questlog_web import quest_control_mods as mods


def _zip_bytes(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def _raw_package(owner, name, version, dependencies=None, categories=None, **extra):
    return {
        "owner": owner,
        "name": name,
        "full_name": f"{owner}-{name}",
        "package_url": f"https://thunderstore.io/c/v-rising/p/{owner}/{name}/",
        "categories": categories or ["Server", "Mods", "Oakveil Update"],
        "is_deprecated": extra.get("is_deprecated", False),
        "has_nsfw_content": extra.get("is_nsfw", False),
        "is_pinned": extra.get("is_pinned", False),
        "rating_score": 4,
        "date_updated": "2026-08-20T00:00:00Z",
        "versions": [{
            "version_number": version,
            "full_name": f"{owner}-{name}-{version}",
            "description": f"{name} description",
            "dependencies": dependencies or [],
            "download_url": f"https://thunderstore.io/package/download/{owner}/{name}/{version}/",
            "downloads": 100,
            "file_size": 1000,
            "date_created": "2026-08-20T00:00:00Z",
            "website_url": "",
            "icon": "https://gcdn.thunderstore.io/icon.png",
            "is_active": True,
        }],
    }


class ThunderstoreCatalogTests(SimpleTestCase):
    def test_normalize_catalog_sorts_versions_and_rejects_bad_identifiers(self):
        package = _raw_package("deca", "Framework", "1.2.0")
        package["versions"].append({
            **package["versions"][0],
            "version_number": "1.10.0",
            "full_name": "deca-Framework-1.10.0",
        })
        invalid = _raw_package("bad owner", "Bad", "1.0.0")

        result = mods.normalize_catalog([package, invalid])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["latest"]["version_number"], "1.10.0")

    def test_hyphenated_owner_and_dependency_are_supported(self):
        raw = [
            _raw_package(
                "team", "Target", "1.0.0",
                dependencies=["sinai-dev-UnityExplorer_IL2CPP-4.9.0"],
            ),
            _raw_package(
                "sinai-dev", "UnityExplorer_IL2CPP", "4.9.0",
                categories=["Server", "Tools"],
            ),
        ]

        plan = mods.resolve_install_plan(
            mods.normalize_catalog(raw), "team", "Target"
        )

        self.assertEqual(
            [item["package"]["full_name"] for item in plan],
            ["sinai-dev-UnityExplorer_IL2CPP", "team-Target"],
        )

    def test_dependency_resolution_treats_declared_versions_as_minimums(self):
        raw = [
            _raw_package(
                "odjit", "KindredCommands", "2.5.8",
                dependencies=[
                    "BepInEx-BepInExPack_V_Rising-1.733.2",
                    "deca-VampireCommandFramework-0.10.4",
                ],
            ),
            _raw_package("BepInEx", "BepInExPack_V_Rising", "1.733.2"),
            _raw_package(
                "deca", "VampireCommandFramework", "0.10.4",
                dependencies=["BepInEx-BepInExPack_V_Rising-1.733.2"],
            ),
        ]

        plan = mods.resolve_install_plan(
            mods.normalize_catalog(raw), "odjit", "KindredCommands"
        )

        self.assertEqual(
            [(item["package"]["name"], item["version"]["version_number"]) for item in plan],
            [
                ("BepInExPack_V_Rising", "1.733.2"),
                ("VampireCommandFramework", "0.10.4"),
                ("KindredCommands", "2.5.8"),
            ],
        )
        self.assertFalse(plan[-1]["is_dependency"])

    def test_dependency_resolution_uses_newest_version_satisfying_all_minimums(self):
        raw = [
            _raw_package(
                "team", "Target", "1.0.0",
                dependencies=["team-Left-1.0.0", "team-Right-1.0.0"],
            ),
            _raw_package("team", "Left", "1.0.0", dependencies=["team-Shared-1.0.0"]),
            _raw_package("team", "Right", "1.0.0", dependencies=["team-Shared-2.0.0"]),
            _raw_package("team", "Shared", "1.0.0"),
        ]
        raw[-1]["versions"].append({
            **raw[-1]["versions"][0],
            "version_number": "2.0.0",
            "full_name": "team-Shared-2.0.0",
        })

        plan = mods.resolve_install_plan(
            mods.normalize_catalog(raw), "team", "Target"
        )

        shared = next(item for item in plan if item["package"]["name"] == "Shared")
        self.assertEqual(shared["version"]["version_number"], "2.0.0")

    def test_dependency_resolution_selects_newer_compatible_version(self):
        framework = _raw_package(
            "deca", "VampireCommandFramework", "0.10.4",
            categories=["Server", "Mods"],
        )
        framework["versions"].append({
            **framework["versions"][0],
            "version_number": "0.11.0",
            "full_name": "deca-VampireCommandFramework-0.11.0",
        })
        catalog = mods.normalize_catalog([
            framework,
            _raw_package(
                "odjit", "KindredCommands", "2.5.8",
                dependencies=["deca-VampireCommandFramework-0.10.4"],
            ),
        ])

        plan = mods.resolve_install_plan(
            catalog, "odjit", "KindredCommands"
        )

        framework_item = next(
            item for item in plan
            if item["package"]["name"] == "VampireCommandFramework"
        )
        self.assertEqual(framework_item["minimum_version"], "0.10.4")
        self.assertEqual(framework_item["version"]["version_number"], "0.11.0")

    def test_client_only_package_is_rejected(self):
        catalog = mods.normalize_catalog([
            _raw_package("team", "ClientUI", "1.0.0", categories=["Client", "Mods"]),
        ])
        with self.assertRaisesRegex(mods.ModManagerError, "marked Server"):
            mods.resolve_install_plan(catalog, "team", "ClientUI")

    def test_catalog_page_includes_every_package_and_marks_compatibility(self):
        catalog = mods.normalize_catalog([
            _raw_package("team", "ServerMod", "1.0.0", categories=["Server", "Mods"]),
            _raw_package("team", "ClientUI", "1.0.0", categories=["Client", "Mods"]),
            _raw_package(
                "team", "OldTool", "1.0.0", categories=["Tools"],
                is_deprecated=True,
            ),
            _raw_package(
                "team", "MatureMod", "1.0.0", categories=["Server", "Mods"],
                is_nsfw=True,
            ),
        ])

        with mock.patch.object(mods, "fetch_catalog", return_value=catalog), mock.patch.object(
            mods, "_installed_map", return_value={}
        ), mock.patch.object(mods, "_restart_is_required", return_value=False):
            result = mods.catalog_page("VRising-VQuest01", page_size=24)

        by_name = {item["name"]: item for item in result["items"]}
        self.assertEqual(result["total"], 4)
        self.assertTrue(by_name["ServerMod"]["server_compatible"])
        self.assertEqual(
            by_name["ServerMod"]["description"],
            "V Rising dedicated-server mod. ServerMod description.",
        )
        self.assertEqual(
            by_name["ServerMod"]["package_url"],
            "https://thunderstore.io/c/v-rising/p/team/ServerMod/",
        )
        self.assertFalse(by_name["ClientUI"]["server_compatible"])
        self.assertTrue(by_name["ClientUI"]["description"].startswith(
            "Client-side V Rising mod."
        ))
        self.assertTrue(by_name["OldTool"]["is_deprecated"])
        self.assertTrue(by_name["MatureMod"]["is_nsfw"])

    def test_framework_description_explains_its_role(self):
        package = mods.normalize_catalog([
            _raw_package("skytech6", "VAMP", "1.3.3")
        ])[0]
        package["latest"]["description"] = "V Rising API Modding Platform"

        description = mods._display_description(package, package["latest"])

        self.assertEqual(
            description,
            "Framework or dependency used by other V Rising mods. "
            "V Rising API Modding Platform.",
        )

    def test_catalog_allows_dependency_update_above_declared_minimum(self):
        framework = _raw_package(
            "deca", "VampireCommandFramework", "0.11.0",
            categories=["Server", "Mods"],
        )
        framework["versions"].append({
            **framework["versions"][0],
            "version_number": "0.10.4",
            "full_name": "deca-VampireCommandFramework-0.10.4",
        })
        catalog = mods.normalize_catalog([
            framework,
            _raw_package(
                "odjit", "KindredCommands", "2.5.8",
                dependencies=["deca-VampireCommandFramework-0.10.4"],
            ),
        ])
        installed = {
            ("deca", "VampireCommandFramework"): {
                "namespace": "deca", "package_name": "VampireCommandFramework",
                "version_number": "0.10.4", "is_dependency": True,
                "dependencies": [],
            },
            ("odjit", "KindredCommands"): {
                "namespace": "odjit", "package_name": "KindredCommands",
                "version_number": "2.5.8", "is_dependency": False,
                "dependencies": ["deca-VampireCommandFramework-0.10.4"],
            },
        }

        with mock.patch.object(mods, "fetch_catalog", return_value=catalog), mock.patch.object(
            mods, "_installed_map", return_value=installed
        ), mock.patch.object(mods, "_restart_is_required", return_value=False):
            result = mods.catalog_page(
                "VRising-VQuest01", search="VampireCommandFramework"
            )

        item = result["items"][0]
        self.assertTrue(item["newer_version_exists"])
        self.assertTrue(item["update_available"])
        self.assertEqual(item["update_blocked_by"], [])

    def test_install_is_allowed_when_newer_dependency_is_installed(self):
        framework = _raw_package(
            "deca", "VampireCommandFramework", "0.11.0",
            categories=["Server", "Mods"],
        )
        framework["versions"].append({
            **framework["versions"][0],
            "version_number": "0.10.4",
            "full_name": "deca-VampireCommandFramework-0.10.4",
        })
        catalog = mods.normalize_catalog([
            framework,
            _raw_package(
                "odjit", "KindredCommands", "2.5.8",
                dependencies=["deca-VampireCommandFramework-0.10.4"],
            ),
        ])
        installed = {
            ("deca", "VampireCommandFramework"): {
                "namespace": "deca", "package_name": "VampireCommandFramework",
                "version_number": "0.11.0", "is_dependency": False,
                "dependencies": [],
            },
        }

        with mock.patch.object(mods, "fetch_catalog", return_value=catalog), mock.patch.object(
            mods, "_installed_map", return_value=installed
        ), mock.patch.object(mods, "_restart_is_required", return_value=False):
            result = mods.catalog_page(
                "VRising-VQuest01", search="KindredCommands"
            )

        self.assertIsNone(result["items"][0]["install_blocked_reason"])

    def test_backend_keeps_newer_installed_dependency(self):
        framework = _raw_package(
            "deca", "VampireCommandFramework", "0.10.4",
            categories=["Server", "Mods"],
        )
        framework["versions"].append({
            **framework["versions"][0],
            "version_number": "0.11.0",
            "full_name": "deca-VampireCommandFramework-0.11.0",
        })
        catalog = mods.normalize_catalog([
            framework,
            _raw_package(
                "odjit", "KindredCommands", "2.5.8",
                dependencies=["deca-VampireCommandFramework-0.10.4"],
            ),
        ])
        installed = {
            ("deca", "VampireCommandFramework"): {
                "namespace": "deca", "package_name": "VampireCommandFramework",
                "version_number": "0.11.0", "is_dependency": False,
                "dependencies": [],
            },
        }

        artifact = SimpleNamespace(path="/tmp/test-artifact")
        with mock.patch.object(mods, "fetch_catalog", return_value=catalog), mock.patch.object(
            mods, "_installed_map", return_value=installed
        ), mock.patch.object(
            mods, "_operation_start", return_value=7
        ), mock.patch.object(
            mods, "download_package_archive", return_value=b"archive"
        ) as download, mock.patch.object(
            mods, "build_deployment_archive",
            return_value=(b"deployment", ["BepInEx/plugins/odjit-KindredCommands/mod.dll"]),
        ), mock.patch.object(
            mods, "stage_artifact", return_value=artifact
        ), mock.patch.object(
            mods, "_run_amp_mutation", new_callable=mock.AsyncMock,
            return_value={"restart_required": True},
        ), mock.patch.object(mods, "_save_installed") as save_installed, mock.patch.object(
            mods, "_set_restart_required"
        ), mock.patch.object(mods, "_operation_finish"), mock.patch.object(
            mods, "remove_staged_artifact"
        ):
            result = mods.perform_install_or_update(
                "VRising-VQuest01", "odjit", "KindredCommands", 1,
                lambda staged: "https://example.invalid/artifact.zip",
            )

        self.assertEqual(download.call_count, 1)
        self.assertEqual(download.call_args.args[0]["full_name"], "odjit-KindredCommands-2.5.8")
        self.assertEqual(result["installed"], ["odjit-KindredCommands-2.5.8"])
        self.assertEqual(save_installed.call_count, 1)
        self.assertEqual(
            save_installed.call_args.args[1]["package"]["name"],
            "KindredCommands",
        )

    def test_removing_newer_dependency_is_still_blocked(self):
        installed = {
            ("deca", "VampireCommandFramework"): {
                "namespace": "deca", "package_name": "VampireCommandFramework",
                "version_number": "0.11.0", "is_dependency": False,
                "dependencies": [],
            },
            ("odjit", "KindredCommands"): {
                "namespace": "odjit", "package_name": "KindredCommands",
                "version_number": "2.5.8", "is_dependency": False,
                "dependencies": ["deca-VampireCommandFramework-0.10.4"],
            },
        }

        with mock.patch.object(mods, "_installed_map", return_value=installed), mock.patch.object(
            mods, "_operation_start"
        ) as operation_start:
            with self.assertRaisesRegex(mods.ModManagerError, "odjit-KindredCommands"):
                mods.perform_remove(
                    "VRising-VQuest01", "deca", "VampireCommandFramework", 1
                )

        operation_start.assert_not_called()

    def test_bepinex_catalog_entry_is_read_only_and_amp_managed(self):
        catalog = mods.normalize_catalog([
            _raw_package(
                "BepInEx", "BepInExPack_V_Rising", "1.733.2",
                categories=["Server", "Client"],
            ),
        ])
        installed = {
            mods.BEPINEX_KEY: {
                "namespace": "BepInEx",
                "package_name": "BepInExPack_V_Rising",
                "version_number": "1.733.2",
                "is_dependency": True,
                "dependencies": [],
            },
        }

        with mock.patch.object(mods, "fetch_catalog", return_value=catalog), mock.patch.object(
            mods, "_installed_map", return_value=installed
        ), mock.patch.object(mods, "_restart_is_required", return_value=False):
            item = mods.catalog_page(
                "VRising-VQuest01", search="BepInExPack_V_Rising"
            )["items"][0]

        self.assertTrue(item["managed_by_amp"])
        self.assertFalse(item["newer_version_exists"])
        self.assertFalse(item["update_available"])
        self.assertIsNone(item["install_blocked_reason"])

    def test_bepinex_actions_are_rejected_before_any_mutation(self):
        with mock.patch.object(mods, "fetch_catalog") as fetch_catalog, mock.patch.object(
            mods, "_installed_map"
        ) as installed_map, mock.patch.object(mods, "_operation_start") as operation_start:
            with self.assertRaisesRegex(mods.ModManagerError, "AMP Runtime Configuration"):
                mods.perform_install_or_update(
                    "VRising-VQuest01", "BepInEx", "BepInExPack_V_Rising", 1,
                    lambda artifact: "https://example.invalid/artifact.zip",
                )
            with self.assertRaisesRegex(mods.ModManagerError, "AMP Runtime Configuration"):
                mods.perform_remove(
                    "VRising-VQuest01", "BepInEx", "BepInExPack_V_Rising", 1
                )

        fetch_catalog.assert_not_called()
        installed_map.assert_not_called()
        operation_start.assert_not_called()

    def test_amp_managed_bepinex_dependency_is_never_deployed(self):
        catalog = mods.normalize_catalog([
            _raw_package(
                "BepInEx", "BepInExPack_V_Rising", "1.733.2",
                categories=["Server", "Client"],
            ),
            _raw_package(
                "Mythic", "ServerLaunchFix", "0.2.0",
                dependencies=["BepInEx-BepInExPack_V_Rising-1.0.0"],
                categories=["Server", "Client"],
            ),
        ])
        artifact = {"id": "1", "filename": "server-launch-fix.zip"}

        with mock.patch.object(mods, "fetch_catalog", return_value=catalog), mock.patch.object(
            mods, "_installed_map", return_value={}
        ), mock.patch.object(
            mods, "_operation_start", return_value=8
        ), mock.patch.object(
            mods, "download_package_archive", return_value=b"archive"
        ) as download, mock.patch.object(
            mods, "build_deployment_archive",
            return_value=(b"deployment", ["BepInEx/plugins/Mythic-ServerLaunchFix/mod.dll"]),
        ), mock.patch.object(
            mods, "stage_artifact", return_value=artifact
        ), mock.patch.object(
            mods, "_run_amp_mutation", new_callable=mock.AsyncMock,
            return_value={"restart_required": True},
        ), mock.patch.object(mods, "_save_installed") as save_installed, mock.patch.object(
            mods, "_set_restart_required"
        ), mock.patch.object(mods, "_operation_finish"), mock.patch.object(
            mods, "remove_staged_artifact"
        ):
            result = mods.perform_install_or_update(
                "VRising-VQuest01", "Mythic", "ServerLaunchFix", 1,
                lambda staged: "https://example.invalid/artifact.zip",
            )

        self.assertEqual(download.call_count, 1)
        self.assertEqual(download.call_args.args[0]["full_name"], "Mythic-ServerLaunchFix-0.2.0")
        self.assertEqual(result["installed"], ["Mythic-ServerLaunchFix-0.2.0"])
        self.assertEqual(save_installed.call_count, 1)


class PackageArchiveTests(SimpleTestCase):
    def setUp(self):
        self.regular = mods.normalize_catalog([
            _raw_package("deca", "Framework", "1.0.0")
        ])[0]

    def test_regular_package_is_repacked_under_namespaced_plugin_folder(self):
        source = _zip_bytes({
            "manifest.json": json.dumps({"name": "Framework"}),
            "README.md": "docs",
            "Framework.dll": b"dll",
            "assets/data.bin": b"data",
            "config/framework.cfg": b"enabled=true",
        })

        deployment, files = mods.build_deployment_archive(
            self.regular, self.regular["latest"], source
        )

        with zipfile.ZipFile(io.BytesIO(deployment)) as archive:
            names = set(archive.namelist())
        self.assertIn("BepInEx/plugins/deca-Framework/Framework.dll", names)
        self.assertIn("BepInEx/plugins/deca-Framework/assets/data.bin", names)
        self.assertIn("BepInEx/config/framework.cfg", names)
        self.assertNotIn("manifest.json", names)
        self.assertEqual(names, set(files))

    def test_update_preserves_existing_config(self):
        source = _zip_bytes({
            "Framework.dll": b"dll",
            "config/framework.cfg": b"new defaults",
        })

        deployment, _ = mods.build_deployment_archive(
            self.regular, self.regular["latest"], source, preserve_config=True
        )

        with zipfile.ZipFile(io.BytesIO(deployment)) as archive:
            self.assertNotIn("BepInEx/config/framework.cfg", archive.namelist())

    def test_update_removes_tracked_old_package_before_extracting_new_version(self):
        previous = {
            "namespace": "deca",
            "package_name": "Framework",
            "version_number": "1.0.0",
            "installed_files": [
                "BepInEx/plugins/deca-Framework/Old.dll",
                "BepInEx/config/framework.cfg",
            ],
        }
        prepared = {
            "package": self.regular,
            "artifact": {"filename": "framework.zip"},
            "artifact_url": "https://example.invalid/framework.zip",
            "previous_installed": previous,
        }

        with mock.patch.object(
            mods, "_ensure_remote_directory", new_callable=mock.AsyncMock
        ), mock.patch.object(
            mods, "_trash_file_if_present", new_callable=mock.AsyncMock
        ), mock.patch.object(
            mods, "_amp_file_call", new_callable=mock.AsyncMock
        ) as amp_call, mock.patch.object(
            mods, "_remote_exists", new_callable=mock.AsyncMock, return_value=True
        ), mock.patch.object(
            mods, "_remove_remote_package", new_callable=mock.AsyncMock
        ) as remove_old, mock.patch.object(
            mods, "_prepare_existing_package_for_update", new_callable=mock.AsyncMock
        ) as prepare_directory:
            asyncio.run(mods._deploy_artifact(object(), prepared))

        remove_old.assert_awaited_once_with(mock.ANY, previous)
        prepare_directory.assert_not_awaited()
        self.assertEqual(amp_call.await_count, 2)
        self.assertEqual(
            amp_call.await_args_list[1].args[2]["ArchivePath"],
            "QuestLogMods/staging/framework.zip",
        )

    def test_old_dlls_are_removed_but_configuration_is_preserved(self):
        previous = {
            "namespace": "deca",
            "package_name": "Framework",
            "installed_files": [
                "BepInEx/plugins/deca-Framework/Old.dll",
                "BepInEx/config/framework.cfg",
            ],
        }

        with mock.patch.object(
            mods, "_trash_directory_if_present", new_callable=mock.AsyncMock
        ), mock.patch.object(
            mods, "_trash_file_if_present", new_callable=mock.AsyncMock
        ) as trash_file:
            asyncio.run(mods._remove_remote_package(object(), previous))

        trashed_files = [call.args[1] for call in trash_file.await_args_list]
        self.assertIn("BepInEx/plugins/deca-Framework/Old.dll", trashed_files)
        self.assertNotIn("BepInEx/config/framework.cfg", trashed_files)

    def test_existing_bepinex_prefix_is_not_nested_twice(self):
        source = _zip_bytes({
            "BepInEx/plugins/Framework.dll": b"dll",
            "BepInEx/config/framework.cfg": b"enabled=true",
        })

        deployment, _ = mods.build_deployment_archive(
            self.regular, self.regular["latest"], source
        )

        with zipfile.ZipFile(io.BytesIO(deployment)) as archive:
            names = set(archive.namelist())
        self.assertIn("BepInEx/plugins/deca-Framework/Framework.dll", names)
        self.assertIn("BepInEx/config/framework.cfg", names)
        self.assertNotIn(
            "BepInEx/plugins/deca-Framework/BepInEx/plugins/Framework.dll",
            names,
        )

    def test_bepinex_wrapper_is_stripped_to_game_root(self):
        loader = mods.normalize_catalog([
            _raw_package("BepInEx", "BepInExPack_V_Rising", "1.733.2")
        ])[0]
        source = _zip_bytes({
            "manifest.json": b"{}",
            "README.md": b"loader docs",
            "BepInExPack_V_Rising/winhttp.dll": b"loader",
            "BepInExPack_V_Rising/doorstop_config.ini": b"config",
            "BepInExPack_V_Rising/BepInEx/core/BepInEx.Core.dll": b"core",
        })

        deployment, files = mods.build_deployment_archive(
            loader, loader["latest"], source
        )

        with zipfile.ZipFile(io.BytesIO(deployment)) as archive:
            names = set(archive.namelist())
        self.assertEqual(names, {
            "winhttp.dll", "doorstop_config.ini", "BepInEx/core/BepInEx.Core.dll",
        })
        self.assertEqual(names, set(files))

    def test_unsafe_archive_path_is_rejected(self):
        source = _zip_bytes({"../escape.dll": b"bad"})
        with self.assertRaisesRegex(mods.ModManagerError, "unsafe path"):
            mods.build_deployment_archive(
                self.regular, self.regular["latest"], source
            )


class ArtifactTests(SimpleTestCase):
    def test_signed_artifact_round_trip(self):
        artifact = mods.stage_artifact(b"zip bytes")
        self.addCleanup(mods.remove_staged_artifact, artifact)

        path = mods.validate_artifact(
            artifact["id"], artifact["filename"], artifact["signature"]
        )

        self.assertEqual(path.read_bytes(), b"zip bytes")

    def test_bad_artifact_signature_is_rejected(self):
        artifact = mods.stage_artifact(b"zip bytes")
        self.addCleanup(mods.remove_staged_artifact, artifact)
        with self.assertRaisesRegex(mods.ModManagerError, "invalid or expired"):
            mods.validate_artifact(
                artifact["id"], artifact["filename"], "bad-signature"
            )


class AmpMutationTests(SimpleTestCase):
    def test_amp_paths_allow_legitimate_underscores(self):
        self.assertEqual(
            mods._amp_path("BepInEx/plugins/team-Mod/a_file.dll"),
            "BepInEx/plugins/team-Mod/a_file.dll",
        )

    def test_amp_false_action_result_is_rejected(self):
        with self.assertRaisesRegex(mods.ModManagerError, "could not extract"):
            mods._require_amp_success(
                {"status": False, "reason": "Archive failed"},
                "extract the package",
            )

        with self.assertRaises(mods.ModManagerError) as failure:
            mods._require_amp_success(
                SimpleNamespace(status=False, reason="Private upstream diagnostics"),
                "restart the server",
            )
        self.assertEqual(failure.exception.public_message, "AMP could not restart the server.")

    def test_raw_amp_file_call_connects_to_selected_instance(self):
        calls = []

        class FakeInstance:
            async def _connect(self):
                calls.append("connect")

            async def _call_api(self, **kwargs):
                calls.append(kwargs["api"])
                return {"status": True}

        result = asyncio.run(mods._amp_file_call(
            FakeInstance(),
            "GetDirectoryListing",
            {"Dir": ""},
            "read the server directory",
        ))

        self.assertEqual(result, {"status": True})
        self.assertEqual(calls, ["connect", "FileManagerPlugin/GetDirectoryListing"])

    def test_running_server_deploys_without_restart_and_marks_pending(self):
        calls = []

        class FakeInstance:
            app_state = SimpleNamespace(name="ready")

        async def fake_connect(_instance_name):
            return FakeInstance()

        async def fake_deploy(_instance, item):
            calls.append("deploy:" + item["package"]["name"])

        prepared = [{"package": {"name": "Framework"}}]
        with mock.patch.object(mods, "_connect_amp_instance", fake_connect), mock.patch.object(
            mods, "_deploy_artifact", fake_deploy
        ):
            result = asyncio.run(mods._run_amp_mutation("VRising-VQuest01", prepared=prepared))

        self.assertEqual(calls, ["deploy:Framework"])
        self.assertFalse(result["server_restarted"])
        self.assertTrue(result["restart_required"])

    def test_stopped_server_stays_stopped(self):
        calls = []

        class FakeInstance:
            app_state = SimpleNamespace(name="stopped")

            async def start_application(self, format_data=False):
                calls.append("start")

        async def fake_connect(_instance_name):
            return FakeInstance()

        async def fake_deploy(_instance, _item):
            calls.append("deploy")

        with mock.patch.object(mods, "_connect_amp_instance", fake_connect), mock.patch.object(
            mods, "_deploy_artifact", fake_deploy
        ):
            result = asyncio.run(mods._run_amp_mutation(
                "VRising-VQuest01", prepared=[{"package": {"name": "Framework"}}]
            ))

        self.assertEqual(calls, ["deploy"])
        self.assertFalse(result["server_restarted"])
        self.assertFalse(result["restart_required"])

    def test_starting_server_deploys_without_restart_and_marks_pending(self):
        calls = []

        class FakeInstance:
            app_state = SimpleNamespace(name="starting")

        async def fake_connect(_instance_name):
            return FakeInstance()

        async def fake_deploy(_instance, _item):
            calls.append("deploy")

        with mock.patch.object(mods, "_connect_amp_instance", fake_connect), mock.patch.object(
            mods, "_deploy_artifact", fake_deploy
        ):
            result = asyncio.run(mods._run_amp_mutation(
                "VRising-VQuest01", prepared=[{"package": {"name": "Framework"}}]
            ))

        self.assertEqual(calls, ["deploy"])
        self.assertFalse(result["server_restarted"])
        self.assertTrue(result["restart_required"])

    def test_explicit_mod_restart_restarts_running_server(self):
        calls = []

        class FakeInstance:
            app_state = SimpleNamespace(name="ready")

            async def current_session_has_permission(self, node):
                calls.append(node)
                return True

            async def restart_application(self, format_data=False):
                calls.append("restart")
                return {"status": True}

        async def fake_connect(_instance_name):
            return FakeInstance()

        with mock.patch.object(mods, "_connect_amp_instance", fake_connect), mock.patch.object(
            mods, "_remote_exists", mock.AsyncMock(return_value=False)
        ):
            result = asyncio.run(
                mods._restart_amp_after_mod_changes("VRising-VQuest01")
            )

        self.assertEqual(calls, [
            "Core.AppManagement.RestartApplication",
            "restart",
        ])
        self.assertTrue(result["server_restarted"])
        self.assertFalse(result["restart_required"])

    def test_restart_permission_failure_is_specific_and_prevents_action(self):
        calls = []

        class FakeInstance:
            app_state = SimpleNamespace(name="ready")

            async def current_session_has_permission(self, node):
                calls.append(node)
                return False

            async def restart_application(self, format_data=False):
                calls.append("restart")
                return {"status": True}

        async def fake_connect(_instance_name):
            return FakeInstance()

        with mock.patch.object(mods, "_connect_amp_instance", fake_connect), mock.patch.object(
            mods, "_remote_exists", mock.AsyncMock(return_value=False)
        ):
            with self.assertRaisesRegex(
                mods.ModManagerError,
                "Core.AppManagement.RestartApplication",
            ):
                asyncio.run(
                    mods._restart_amp_after_mod_changes("VRising-VQuest01")
                )

        self.assertEqual(calls, ["Core.AppManagement.RestartApplication"])

    def test_explicit_mod_restart_does_not_start_stopped_server(self):
        class FakeInstance:
            app_state = SimpleNamespace(name="stopped")

        async def fake_connect(_instance_name):
            return FakeInstance()

        with mock.patch.object(mods, "_connect_amp_instance", fake_connect), mock.patch.object(
            mods, "_remote_exists", mock.AsyncMock(return_value=False)
        ):
            result = asyncio.run(
                mods._restart_amp_after_mod_changes("VRising-VQuest01")
            )

        self.assertFalse(result["server_restarted"])
        self.assertTrue(result["server_was_stopped"])

    def test_pending_ql_bridge_is_activated_during_chosen_restart(self):
        calls = []

        class FakeInstance:
            app_state = SimpleNamespace(name="ready")

            async def current_session_has_permission(self, node):
                calls.append(node)
                return True

            async def stop_application(self):
                calls.append("stop")
                self.app_state = SimpleNamespace(name="stopped")
                return {"status": True}

            async def start_application(self, format_data=False):
                calls.append("start")
                return {"status": True}

        instance = FakeInstance()

        async def fake_connect(_instance_name):
            return instance

        async def fake_activate(_instance):
            calls.append("activate")

        with mock.patch.object(mods, "_connect_amp_instance", fake_connect), mock.patch.object(
            mods, "_remote_exists", mock.AsyncMock(return_value=True)
        ), mock.patch.object(
            mods, "_activate_pending_questlog_ql", fake_activate
        ), mock.patch.object(
            mods.asyncio, "sleep", mock.AsyncMock(return_value=None)
        ):
            result = asyncio.run(
                mods._restart_amp_after_mod_changes("VRising-VQuest01")
            )

        self.assertEqual(calls, [
            "Core.AppManagement.StopApplication",
            "Core.AppManagement.StartApplication",
            "stop",
            "activate",
            "start",
        ])
        self.assertTrue(result["server_restarted"])
        self.assertTrue(result["bridge_updated"])
