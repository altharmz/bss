"""The rendered lab manifests (#775): security, probes, resources, secrets, the sizing-only
overlay rule (K-04) and the connection budget (portability rule 5); the web Deployment and
the ingress routes and headers (#776); the ServiceAccounts and NetworkPolicies (K-11, #778);
the api's autoscaler, the disruption budgets, the spread and the namespace's limits (#780).

Renders deploy/k8s with the pinned kustomize (make lab-tools, or one on PATH); no cluster.
"""

import copy
import json
import re
import sys
import unittest
from pathlib import Path

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_manifests as manifests  # noqa: E402
import lab_netcheck as netcheck  # noqa: E402

ROOT = SCRIPTS.parent
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
HEADERS = json.loads((ROOT / "frontend" / "security-headers.json").read_text())
HOST = "bss.lab.localhost"
# the users of the images: the bss runtime image's and nginx-unprivileged's (docker/web)
USERS = {"Deployment/web": 101}


def rendered(directory):
    return manifests.render(directory, lab.tool("kustomize"))


class Rendered(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = rendered(manifests.BASE)
        cls.local = rendered(manifests.LOCAL)

    def deployment(self, name, docs=None):
        return manifests.find(docs or self.local, "Deployment", name)

    def container(self, name, docs=None):
        return self.deployment(name, docs)["spec"]["template"]["spec"]["containers"][0]


class SecurityTests(Rendered):
    def test_the_namespace_enforces_restricted_in_every_mode(self):
        labels = manifests.find(self.local, "Namespace", "bss")["metadata"]["labels"]
        for mode in ("enforce", "audit", "warn"):
            self.assertEqual(labels[f"pod-security.kubernetes.io/{mode}"], "restricted")

    def test_every_pod_meets_the_restricted_profile_and_hardening(self):
        specs = dict(manifests.pod_specs(self.local))
        self.assertEqual(
            set(specs),
            {
                *("Deployment/api", "Deployment/worker", "Deployment/billing-worker"),
                *("Deployment/mcp", "Deployment/web", "Job/bss-migrate"),
            },
        )
        for name, spec in specs.items():
            with self.subTest(name):
                pod = spec["securityContext"]
                self.assertTrue(pod["runAsNonRoot"])
                self.assertEqual(pod["runAsUser"], USERS.get(name, 1000))
                self.assertEqual(pod["seccompProfile"], {"type": "RuntimeDefault"})
                self.assertFalse(spec["automountServiceAccountToken"])
                volumes = {v["name"]: v for v in spec["volumes"]}
                self.assertIn("emptyDir", volumes["tmp"])
                for container in spec["containers"]:
                    context = container["securityContext"]
                    self.assertFalse(context["allowPrivilegeEscalation"])
                    self.assertTrue(context["readOnlyRootFilesystem"])
                    self.assertEqual(context["capabilities"], {"drop": ["ALL"]})
                    self.assertNotIn("privileged", context)
                    mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
                    self.assertEqual(mounts["tmp"], "/" + "tmp")

    def test_the_one_shot_database_users_wait_for_the_policy_to_reach_them(self):
        # a new pod's NetworkPolicy rules arrive seconds after it starts (#778)
        for kind, name in (("Job", "bss-migrate"), ("Deployment", "worker")):
            with self.subTest(name):
                spec = manifests.find(self.local, kind, name)["spec"]["template"]["spec"]
                (wait,) = spec["initContainers"]
                self.assertEqual(wait["name"], "wait-for-database")
                self.assertIn('("bss-db-rw", 5432)', wait["command"][-1])
                self.assertEqual(wait["image"], spec["containers"][0]["image"])
                context = wait["securityContext"]
                self.assertFalse(context["allowPrivilegeEscalation"])
                self.assertTrue(context["readOnlyRootFilesystem"])
                self.assertEqual(context["capabilities"], {"drop": ["ALL"]})
                self.assertEqual(set(wait["resources"]), {"requests", "limits"})

    def test_every_container_has_requests_and_limits(self):
        for name, spec in manifests.pod_specs(self.local):
            for container in spec["containers"]:
                with self.subTest(name):
                    resources = container["resources"]
                    for key in ("requests", "limits"):
                        self.assertEqual(set(resources[key]), {"cpu", "memory"})
        database = manifests.find(self.local, "Cluster", "bss-db")["spec"]["resources"]
        self.assertEqual(set(database), {"requests", "limits"})

    def test_no_secret_object_and_secrets_only_by_reference(self):
        for docs in (self.base, self.local):
            self.assertFalse([d for d in docs if d["kind"] == "Secret"])
        text = yaml.safe_dump_all(self.local)
        self.assertNotRegex(text, r"(?i)password:\s*\S")
        for doc in self.local:
            if doc["kind"] == "ConfigMap":
                with self.subTest(doc["metadata"]["name"]):
                    self.assertFalse(
                        {k for k in doc["data"] if re.search("SECRET|TOKEN|PASSWORD", k)}
                    )

    def test_nothing_under_deploy_holds_a_secret_value(self):
        for path in sorted((ROOT / "deploy").rglob("*.yaml")):
            with self.subTest(str(path.relative_to(ROOT))):
                for doc in yaml.safe_load_all(path.read_text()):
                    if isinstance(doc, dict):
                        self.assertNotIn(doc.get("kind"), ("Secret", "SealedSecret"))
                        self.assertNotIn("stringData", doc)

    def test_the_app_reaches_the_primary_with_the_generated_password(self):
        for name in ("api", "worker"):
            env = {e["name"]: e for e in self.container(name)["env"]}
            self.assertEqual(
                env["DB_PASSWORD"]["valueFrom"]["secretKeyRef"],
                {"name": "bss-db-credentials", "key": "password"},
            )
            self.assertEqual(
                env["DATABASE_URL"]["value"], "postgresql://bss:$(DB_PASSWORD)@bss-db-rw:5432/bss"
            )
        cluster = manifests.find(self.local, "Cluster", "bss-db")["spec"]
        self.assertEqual(cluster["bootstrap"]["initdb"]["secret"], {"name": "bss-db-credentials"})
        self.assertFalse(cluster["enableSuperuserAccess"])


class ProbeTests(Rendered):
    def test_api_two_processes_startup_and_readiness_on_healthz_liveness_on_livez(self):
        api = self.container("api")
        self.assertEqual(
            manifests.find(self.local, "ConfigMap", "bss-config")["data"]["WEB_CONCURRENCY"], "2"
        )
        self.assertEqual(api["startupProbe"]["httpGet"]["path"], "/healthz")
        self.assertEqual(api["readinessProbe"]["httpGet"]["path"], "/healthz")
        self.assertEqual(api["livenessProbe"]["httpGet"]["path"], "/livez")
        # compose.prod.yaml's start_period: up to 3 minutes
        probe = api["startupProbe"]
        self.assertGreaterEqual(probe["periodSeconds"] * probe["failureThreshold"], 180)
        self.assertIn("preStop", api["lifecycle"])

    def test_worker_two_replicas_compose_probe_prestop_and_60_s_grace(self):
        worker = self.deployment("worker")
        self.assertEqual(worker["spec"]["replicas"], 2)
        spec = worker["spec"]["template"]["spec"]
        self.assertEqual(spec["terminationGracePeriodSeconds"], 60)
        container = spec["containers"][0]
        self.assertEqual(container["command"], ["python", "-m", "app.worker"])
        compose = yaml.safe_load((ROOT / "compose.prod.yaml").read_text())
        test = compose["services"]["worker"]["healthcheck"]["test"]
        # the same command; compose doubles the $ against its own interpolation
        expected = [part.replace("$$", "$") for part in test[1:]]
        for probe in ("startupProbe", "livenessProbe"):
            self.assertEqual(container[probe]["exec"]["command"], expected)
        self.assertEqual(container["livenessProbe"]["periodSeconds"], 60)
        self.assertIn("preStop", container["lifecycle"])
        self.assertNotIn(
            "Service/worker", {f"{d['kind']}/{d['metadata']['name']}" for d in self.local}
        )

    def test_a_busy_database_is_not_restarted_like_a_dead_one(self):
        """#899: with every CPU busy the liveness probe timed out three times in a row (the
        operator's default, 30 s) and the kubelet restarted a working database."""
        cluster = manifests.find(self.local, "Cluster", "bss-db")["spec"]
        self.assertGreaterEqual(cluster["livenessProbeTimeout"], 300)
        # an explicit threshold would override it (the operator's documentation)
        liveness = cluster.get("probes", {}).get("liveness", {})
        self.assertNotIn("failureThreshold", liveness)

    def test_mcp_one_replica_recreate_on_a_read_write_once_volume(self):
        mcp = self.deployment("mcp")
        self.assertEqual(mcp["spec"]["replicas"], 1)
        self.assertEqual(mcp["spec"]["strategy"], {"type": "Recreate"})
        claim = manifests.find(self.local, "PersistentVolumeClaim", "mcp-data")
        self.assertEqual(claim["spec"]["accessModes"], ["ReadWriteOnce"])
        volumes = {v["name"]: v for v in mcp["spec"]["template"]["spec"]["volumes"]}
        self.assertEqual(volumes["data"]["persistentVolumeClaim"], {"claimName": "mcp-data"})
        container = self.container("mcp")
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            self.assertEqual(container[probe]["httpGet"]["path"], "/healthz")

    def test_migration_job_runs_alembic_once(self):
        job = manifests.find(self.local, "Job", "bss-migrate")
        self.assertEqual(job["spec"]["backoffLimit"], 0)
        container = job["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(container["command"], ["alembic", "upgrade", "head"])
        self.assertEqual(job["metadata"]["annotations"]["argocd.argoproj.io/hook"], "PreSync")

    def test_two_images_without_a_digest_and_third_party_images_pinned(self):
        images = {
            c["image"] for _, spec in manifests.pod_specs(self.local) for c in spec["containers"]
        }
        self.assertEqual(
            images, {"k3d-bss-lab-registry:5000/bss", "k3d-bss-lab-registry:5000/bss-web"}
        )
        base_images = {
            c["image"] for _, spec in manifests.pod_specs(self.base) for c in spec["containers"]
        }
        self.assertEqual(base_images, {"bss", "bss-web"})
        self.assertEqual(self.container("web")["image"], "k3d-bss-lab-registry:5000/bss-web")
        database = manifests.find(self.local, "Cluster", "bss-db")["spec"]["imageName"]
        self.assertRegex(database, DIGEST)

    def test_set_image_points_every_workload_at_the_digest(self):
        docs = copy.deepcopy(self.local)
        reference = "k3d-bss-lab-registry:5000/bss@sha256:" + "a" * 64
        web = "k3d-bss-lab-registry:5000/bss-web@sha256:" + "b" * 64
        manifests.set_image(docs, "k3d-bss-lab-registry:5000/bss", reference)
        manifests.set_image(docs, "k3d-bss-lab-registry:5000/bss-web", web)
        images = {
            name: container["image"]
            for name, spec in manifests.pod_specs(docs)
            for container in spec["containers"]
        }
        self.assertEqual(images.pop("Deployment/web"), web)
        self.assertEqual(set(images.values()), {reference})
        with self.assertRaises(ValueError):
            manifests.set_image(docs, "other", reference)


class OverlayRuleTests(Rendered):
    def overlay(self):
        return yaml.safe_load((manifests.LOCAL / "kustomization.yaml").read_text())

    def test_the_local_overlay_is_sizing_only(self):
        self.assertEqual(manifests.overlay_violations(self.overlay()), [])

    def test_the_overlay_changes_nothing_but_sizing_in_the_rendered_output(self):
        def strip(doc):
            doc = copy.deepcopy(doc)
            spec = doc.get("spec", {})
            for key in (
                "replicas",
                "resources",
                "storageClassName",
                "instances",
                "minReplicas",
                "maxReplicas",
            ):
                spec.pop(key, None)
            spec.get("storage", {}).pop("size", None)
            spec.get("storage", {}).pop("storageClass", None)
            spec.get("postgresql", {}).pop("parameters", None)
            pod = spec.get("template", {}).get("spec", {})
            for container in pod.get("initContainers", []) + pod.get("containers", []):
                container.pop("resources", None)
                container["image"] = container["image"].rsplit("/", 1)[-1]  # the registry
            return doc

        self.assertEqual([strip(d) for d in self.base], [strip(d) for d in self.local])

    def test_anything_but_sizing_is_rejected(self):
        containers = "/spec/template/spec/containers/0"
        bad = {
            "env": ("Deployment", op("add", f"{containers}/env/-", {"name": "APP_ENV"})),
            "probe": ("Deployment", op("remove", f"{containers}/livenessProbe")),
            "security": (
                "Deployment",
                op("replace", "/spec/template/spec/securityContext/runAsNonRoot", False),
            ),
            "bootstrap": ("Cluster", op("replace", "/spec/bootstrap", {})),
        }
        for name, (kind, operation) in bad.items():
            with self.subTest(name):
                overlay = {**self.overlay(), "patches": [patch(kind, operation)]}
                self.assertTrue(manifests.overlay_violations(overlay))
        for key, value in (
            ("patches", [{"target": {"kind": "Deployment"}, "path": "patch.yaml"}]),
            ("configMapGenerator", [{"name": "x"}]),
            ("resources", ["../../base", "extra.yaml"]),
            ("images", [{"name": "bss", "newName": "r/bss", "digest": "sha256:" + "a" * 64}]),
            ("images", [{"name": "bss-web", "newName": "r/bss-web", "newTag": "1"}]),
            ("images", [{"name": "nginx", "newName": "r/nginx"}]),
            ("components", ["../../components/loadtest"]),
        ):
            with self.subTest(key):
                self.assertTrue(manifests.overlay_violations({**self.overlay(), key: value}))

    def test_sizing_patches_are_accepted(self):
        sizing = patch(
            "Deployment",
            op("replace", "/spec/replicas", 3),
            op("replace", "/spec/template/spec/containers/0/resources/limits/memory", "1Gi"),
        )
        overlay = {**self.overlay(), "patches": [sizing]}
        self.assertEqual(manifests.overlay_violations(overlay), [])


class ComponentRuleTests(Rendered):
    """The components (K-04): loadtest (K-17, #786), which adds only the test environment and
    the pinned clock, and tracing (#937), the collector's address, the share and its path."""

    def component(self):
        return yaml.safe_load((manifests.LOADTEST / "kustomization.yaml").read_text())

    def test_the_components_are_these_and_keep_the_rule(self):
        names = sorted(p.name for p in manifests.COMPONENTS.iterdir() if p.is_dir())
        self.assertEqual(names, ["loadtest", "tracing"])
        self.assertEqual(manifests.components_violations(), [])

    def test_the_component_adds_the_test_environment_and_the_clock_and_nothing_else(self):
        measured = manifests.render_with(
            manifests.LOCAL, [manifests.LOADTEST], lab.tool("kustomize")
        )
        added = {}
        stripped = []
        for doc in copy.deepcopy(measured):
            if doc["kind"] == "Deployment":
                container = doc["spec"]["template"]["spec"]["containers"][0]
                extra = [
                    e
                    for e in container.get("env", [])
                    if e["name"] in ("APP_ENV", "WORKER_FAKE_NOW")
                ]
                if extra:
                    added[doc["metadata"]["name"]] = tuple(extra)
                    container["env"] = [e for e in container["env"] if e not in extra]
            stripped.append(doc)
        self.assertEqual(stripped, self.local)
        self.assertEqual(added, manifests.LOADTEST_ENV)
        # explicit env wins over bss-config's APP_ENV=staging, which stays for everything else
        self.assertEqual(
            manifests.find(measured, "ConfigMap", "bss-config")["data"]["APP_ENV"], "staging"
        )
        for name in ("worker", "billing-worker"):
            env = self.container(name, measured)["env"]
            self.assertIn(manifests.FAKE_NOW_ENV, env, name)
            self.assertNotIn("optional", json.dumps(env), "a missing date must stop the pod")
        self.assertNotIn("WORKER_FAKE_NOW", json.dumps(self.container("api", measured)))

    def test_anything_but_the_test_environment_and_the_clock_is_rejected(self):
        env_path = "/spec/template/spec/containers/0/env/-"

        def entry(name, *operations, kind="Deployment"):
            return {
                "target": {"kind": kind, "name": name},
                "patch": yaml.safe_dump(list(operations)),
            }

        bad = {
            "another variable": entry(
                "api", op("add", env_path, {"name": "LOG_LEVEL", "value": "debug"})
            ),
            "another environment": entry(
                "api", op("add", env_path, {"name": "APP_ENV", "value": "prod"})
            ),
            "a literal clock": entry(
                "worker",
                op(
                    "add",
                    env_path,
                    {"name": "WORKER_FAKE_NOW", "value": "2026-12-01T00:31:00+03:00"},
                ),
            ),
            "the clock on the api": entry("api", op("add", env_path, manifests.FAKE_NOW_ENV)),
            "a replace": entry(
                "worker",
                op("replace", "/spec/template/spec/containers/0/env/0", manifests.TEST_ENV),
            ),
            "a sizing patch": entry("worker", op("replace", "/spec/replicas", 1)),
            "the mcp": entry("mcp", op("add", env_path, manifests.TEST_ENV)),
            "a ConfigMap": entry(
                "bss-config", op("replace", "/data/APP_ENV", "test"), kind="ConfigMap"
            ),
            "a patch file": {"target": {"kind": "Deployment", "name": "api"}, "path": "patch.yaml"},
        }
        for name, patch_entry in bad.items():
            with self.subTest(name):
                component = {**self.component(), "patches": [patch_entry]}
                self.assertTrue(manifests.component_violations("loadtest", component))
        for key, value in (("resources", ["extra.yaml"]), ("configMapGenerator", [{"name": "x"}])):
            with self.subTest(key):
                component = {**self.component(), key: value}
                self.assertTrue(manifests.component_violations("loadtest", component))
        with self.subTest("another component"):
            self.assertEqual(
                manifests.component_violations("fast-clock", self.component()),
                ["components/fast-clock: the only component allowed is loadtest or tracing (K-04)"],
            )
        with self.subTest("a kustomization, not a component"):
            component = {**self.component(), "kind": "Kustomization"}
            self.assertTrue(manifests.component_violations("loadtest", component))


def op(name, path, value=None):
    return {"op": name, "path": path, **({} if value is None else {"value": value})}


def patch(kind, *operations):
    """An overlay `patches` entry: an inline JSON patch on `kind`."""
    return {"target": {"kind": kind}, "patch": yaml.safe_dump(list(operations))}


class WebTests(Rendered):
    def test_web_two_replicas_on_port_8080_probed_on_the_ui(self):
        web = self.deployment("web")
        self.assertEqual(web["spec"]["replicas"], 2)
        container = self.container("web")
        self.assertEqual(container["ports"], [{"name": "http", "containerPort": 8080}])
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            self.assertEqual(container[probe]["httpGet"], {"path": "/", "port": "http"})
        self.assertIn("preStop", container["lifecycle"])
        # spread over the agents (AvailabilityTests)
        self.assertTrue(web["spec"]["template"]["spec"]["topologySpreadConstraints"])
        service = manifests.find(self.local, "Service", "web")["spec"]
        self.assertEqual(service["ports"][0]["targetPort"], "http")

    def test_the_web_image_runs_as_the_user_the_manifest_names(self):
        dockerfile = (ROOT / "docker" / "web" / "Dockerfile").read_text()
        users = re.findall(r"(?m)^USER (\S+)$", dockerfile)
        self.assertEqual(users[-1], str(USERS["Deployment/web"]))
        self.assertIn("listen 8080;", (ROOT / "docker" / "web" / "nginx.conf").read_text())


class IngressTests(Rendered):
    # (path, path type) -> service, as the shared Caddy routes production (docs/mcp.md,
    # docs/decisions/infra.md)
    MCP = (
        *("/mcp", "/authorize", "/token", "/register", "/revoke", "/login"),
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
        "/.well-known/oauth-authorization-server",
        "/.well-known/openid-configuration",
    )

    def ingresses(self):
        return {d["metadata"]["name"]: d for d in self.local if d["kind"] == "Ingress"}

    def routes(self, ingress):
        """The routes of the one host (`localhost` went with TLS, #787)."""
        rules = {rule["host"]: rule["http"]["paths"] for rule in ingress["spec"]["rules"]}
        self.assertEqual(set(rules), {HOST})
        self.assertEqual(ingress["spec"]["ingressClassName"], "traefik")
        return {(p["path"], p["pathType"]): p["backend"]["service"]["name"] for p in rules[HOST]}

    def test_one_host_routed_as_production(self):
        ingresses = self.ingresses()
        self.assertEqual(set(ingresses), {"bss-mcp", "bss-monitoring", "bss-api", "bss-web"})
        self.assertEqual(
            self.routes(ingresses["bss-mcp"]), {(path, "Exact"): "mcp" for path in self.MCP}
        )
        self.assertEqual(
            self.routes(ingresses["bss-monitoring"]),
            {("/healthz", "Exact"): "api", ("/billing-status", "Exact"): "api"},
        )
        self.assertEqual(
            self.routes(ingresses["bss-api"]),
            {("/tmf-api", "Prefix"): "api", ("/internal", "Prefix"): "api"},
        )
        self.assertEqual(self.routes(ingresses["bss-web"]), {("/", "Prefix"): "web"})
        services = {d["metadata"]["name"] for d in self.local if d["kind"] == "Service"}
        self.assertLessEqual({"api", "mcp", "web"}, services)

    def test_the_catch_all_ranks_below_every_other_route(self):
        annotations = self.ingresses()["bss-web"]["metadata"]["annotations"]
        self.assertEqual(annotations["traefik.ingress.kubernetes.io/router.priority"], "1")
        for name in ("bss-mcp", "bss-monitoring", "bss-api"):
            with self.subTest(name):
                annotations = self.ingresses()[name]["metadata"].get("annotations", {})
                self.assertNotIn("traefik.ingress.kubernetes.io/router.priority", annotations)

    def test_the_api_routes_send_exactly_the_security_headers(self):
        middleware = manifests.find(self.local, "Middleware", "security-headers")
        self.assertEqual(middleware["metadata"]["namespace"], "bss")
        self.assertEqual(middleware["spec"]["headers"]["customResponseHeaders"], HEADERS)
        reference = "bss-security-headers@kubernetescrd"  # <namespace>-<name>
        for name, ingress in self.ingresses().items():
            with self.subTest(name):
                middlewares = (
                    ingress["metadata"]
                    .get("annotations", {})
                    .get("traefik.ingress.kubernetes.io/router.middlewares")
                )
                # the UI's headers come from the web image; the connector's login page and
                # the monitoring routes get none, as in Caddy
                self.assertEqual(middlewares, reference if name == "bss-api" else None)

    def test_every_route_is_served_with_the_hosts_certificate(self):
        """#787: each Ingress names the Secret cert-manager writes the host's certificate
        to (deploy/k8s/tls), for its one host."""
        tls = rendered(manifests.TLS)
        (certificate,) = [
            d for d in tls if d["kind"] == "Certificate" and HOST in d["spec"].get("dnsNames", [])
        ]
        self.assertEqual(certificate["metadata"]["namespace"], "bss")
        for name, ingress in self.ingresses().items():
            with self.subTest(name):
                self.assertEqual(
                    ingress["spec"]["tls"],
                    [{"hosts": [HOST], "secretName": certificate["spec"]["secretName"]}],
                )

    def test_the_connector_and_lab_smoke_use_the_ingress_over_https(self):
        config = manifests.find(self.local, "ConfigMap", "bss-mcp-config")["data"]
        cluster = yaml.safe_load((ROOT / "deploy" / "k3d" / "cluster.yaml").read_text())
        ports = {p["port"].rsplit(":", 1)[1]: p["port"].split(":")[1] for p in cluster["ports"]}
        # the OAuth issuer over HTTPS on the lab host (RFC 8414), as the MCP SDK wants it
        self.assertEqual(config["MCP_PUBLIC_URL"], f"https://{HOST}:{ports['443']}")
        import lab_workloads  # noqa: PLC0415 - only for its constants

        self.assertEqual(lab_workloads.MCP_URL, config["MCP_PUBLIC_URL"])
        self.assertEqual(lab_workloads.INGRESS_URL, f"https://{HOST}:{ports['443']}")
        self.assertEqual(lab_workloads.HTTP_URL, f"http://{HOST}:{ports['80']}")


class ConnectionBudgetTests(Rendered):
    def test_the_workloads_stay_below_max_connections(self):
        for docs in (self.base, self.local):
            budget = manifests.connection_budget(docs)
            self.assertLessEqual(budget.total, budget.limit, str(budget))

    def test_the_budget_counts_every_process_pool_and_poller(self):
        budget = manifests.connection_budget(self.local)
        # (5 api pods at the autoscaler's maximum + 1 rollout pod) x 2 processes x (10 + 1),
        # (2 workers + 1) x 2, (1 billing worker + 1) x 2, migration 1 + tools 3 + operator 5
        self.assertEqual((budget.api, budget.worker, budget.pool, budget.other), (132, 6, 4, 9))
        self.assertEqual(budget.limit, 157)

    def test_the_billing_workers_stay_within_their_derived_maximum(self):
        """#782: what max_connections leaves after the api at its maximum: (157 - 147) / 2
        pods, less the rollout's extra one, is 4; the pool stays within it, from #784 at
        its ScaledObject's maximum (scripts/test_lab_autoscaling.py checks that one)."""
        scaled = rendered(manifests.AUTOSCALING)
        for docs in (self.base, self.local):
            self.assertEqual(manifests.pool_max_replicas(docs), 4)
            pool = manifests.most(self.deployment("billing-worker", docs), docs + scaled)
            self.assertLessEqual(pool, manifests.pool_max_replicas(docs))
        docs = copy.deepcopy(self.local) + copy.deepcopy(scaled)
        keda = manifests.find(docs, "ScaledObject", "billing-worker")
        keda["spec"]["maxReplicaCount"] = 4
        budget = manifests.connection_budget(docs)
        self.assertLessEqual(budget.total, budget.limit, str(budget))  # 4 and their surge fit
        keda["spec"]["maxReplicaCount"] = 5
        budget = manifests.connection_budget(docs)
        self.assertGreater(budget.total, budget.limit, str(budget))

    def test_the_derived_pool_maximum_follows_max_connections(self):
        docs = copy.deepcopy(self.local)
        parameters = manifests.find(docs, "Cluster", "bss-db")["spec"]["postgresql"]["parameters"]
        parameters["max_connections"] = "150"  # #780's value: no room left for a pool
        self.assertEqual(manifests.pool_max_replicas(docs), 0)
        parameters["max_connections"] = "170"  # 10 more: 5 more pods, less their surge
        self.assertEqual(manifests.pool_max_replicas(docs), 8)

    def test_too_many_replicas_break_the_budget(self):
        docs = copy.deepcopy(self.local)
        manifests.find(docs, "HorizontalPodAutoscaler", "api")["spec"]["maxReplicas"] = 6
        budget = manifests.connection_budget(docs)
        self.assertGreater(budget.total, budget.limit, str(budget))

    def test_a_surge_counts_against_the_budget(self):
        docs = copy.deepcopy(self.local)
        self.deployment("api", docs)["spec"]["strategy"]["rollingUpdate"]["maxSurge"] = 2
        budget = manifests.connection_budget(docs)
        self.assertGreater(budget.total, budget.limit, str(budget))
        worker = self.deployment("worker")
        self.assertEqual(manifests.surge(worker), 1)  # the default 25 % of 2, rounded up
        recreate = self.deployment("mcp")
        self.assertEqual(manifests.surge(recreate), 0)


class AutoscalerTests(Rendered):
    def hpa(self, docs=None):
        return manifests.find(docs or self.local, "HorizontalPodAutoscaler", "api")

    def test_the_api_scales_on_cpu_from_two(self):
        spec = self.hpa()["spec"]
        self.assertEqual(
            spec["scaleTargetRef"], {"apiVersion": "apps/v1", "kind": "Deployment", "name": "api"}
        )
        self.assertEqual(spec["minReplicas"], manifests.API_MIN_REPLICAS)
        (metric,) = spec["metrics"]
        self.assertEqual(metric["resource"]["name"], "cpu")
        self.assertEqual(metric["resource"]["target"]["type"], "Utilization")
        # utilization is of the request, so the pods must request CPU
        self.assertIn("cpu", self.container("api")["resources"]["requests"])

    def test_the_maximum_is_derived_from_max_connections(self):
        for docs in (self.base, self.local):
            self.assertEqual(
                self.hpa(docs)["spec"]["maxReplicas"], manifests.api_max_replicas(docs)
            )
        self.assertEqual(self.hpa()["spec"]["maxReplicas"], 5)
        self.assertGreater(self.hpa()["spec"]["maxReplicas"], self.hpa()["spec"]["minReplicas"])

    def test_the_derived_maximum_follows_max_connections(self):
        docs = copy.deepcopy(self.local)
        parameters = manifests.find(docs, "Cluster", "bss-db")["spec"]["postgresql"]["parameters"]
        parameters["max_connections"] = "100"
        # 97 - 6 - 9 = 82 connections: 3 pods of 22, less the rollout's one
        self.assertEqual(manifests.api_max_replicas(docs), 2)

    def test_no_replicas_on_the_api_in_git(self):
        for docs in (self.base, self.local):
            self.assertNotIn("replicas", self.deployment("api", docs)["spec"])
        overlay = (manifests.LOCAL / "kustomization.yaml").read_text()
        self.assertNotIn("name: api", overlay)

    def test_a_rollout_adds_one_api_pod_and_removes_none_first(self):
        strategy = self.deployment("api")["spec"]["strategy"]
        self.assertEqual(strategy["rollingUpdate"], {"maxSurge": 1, "maxUnavailable": 0})


class AvailabilityTests(Rendered):
    SPREAD = ("api", "worker", "web")

    def test_a_disruption_budget_for_api_worker_and_web(self):
        budgets = [d for d in self.local if d["kind"] == "PodDisruptionBudget"]
        self.assertEqual(sorted(b["metadata"]["name"] for b in budgets), sorted(self.SPREAD))
        for budget in budgets:
            name = budget["metadata"]["name"]
            spec = budget["spec"]
            self.assertEqual(spec["maxUnavailable"], 1, name)
            self.assertEqual(spec["unhealthyPodEvictionPolicy"], "AlwaysAllow", name)
            pod_labels = self.deployment(name)["spec"]["template"]["metadata"]["labels"]
            self.assertTrue(manifests.selects(spec["selector"], pod_labels), name)
            # the budget leaves at least one pod of each standing
            least = self.hpa_min(name)
            self.assertGreater(least - spec["maxUnavailable"], 0, name)

    def hpa_min(self, name):
        hpa = manifests.autoscaler(self.local, name)
        return hpa["spec"]["minReplicas"] if hpa else self.deployment(name)["spec"]["replicas"]

    def test_spread_over_the_agents_one_by_one(self):
        for name in self.SPREAD:
            spec = self.deployment(name)["spec"]["template"]["spec"]
            (term,) = spec["affinity"]["nodeAffinity"][
                "requiredDuringSchedulingIgnoredDuringExecution"
            ]["nodeSelectorTerms"]
            self.assertEqual(
                term["matchExpressions"],
                [{"key": "node-role.kubernetes.io/control-plane", "operator": "DoesNotExist"}],
            )
            (spread,) = spec["topologySpreadConstraints"]
            self.assertEqual(spread["topologyKey"], "kubernetes.io/hostname")
            self.assertEqual(spread["maxSkew"], 1)
            self.assertEqual(spread["whenUnsatisfiable"], "DoNotSchedule")
            self.assertEqual(spread["nodeTaintsPolicy"], "Honor")  # a drained node is left out
            labels = self.deployment(name)["spec"]["template"]["metadata"]["labels"]
            self.assertEqual(spread["labelSelector"]["matchLabels"], labels)
            self.assertNotIn("podAntiAffinity", spec["affinity"])

    def test_a_lost_node_s_pods_are_replaced_after_10_s_not_300(self):
        """#825: with the default toleration 3 of 5 api pods carried the 1x peak for five
        minutes and refused requests at the in-flight bound."""
        for name in self.SPREAD:
            tolerations = self.deployment(name)["spec"]["template"]["spec"]["tolerations"]
            self.assertEqual(
                {t["key"]: (t["effect"], t["tolerationSeconds"]) for t in tolerations},
                {
                    "node.kubernetes.io/not-ready": ("NoExecute", 10),
                    "node.kubernetes.io/unreachable": ("NoExecute", 10),
                },
                name,
            )

    def test_mcp_stays_where_its_volume_is(self):
        spec = self.deployment("mcp")["spec"]["template"]["spec"]
        self.assertNotIn("topologySpreadConstraints", spec)
        self.assertNotIn(
            "PodDisruptionBudget/mcp", {f"{d['kind']}/{d['metadata']['name']}" for d in self.local}
        )


class NamespaceLimitTests(Rendered):
    def quota(self, docs=None):
        return manifests.find(docs or self.local, "ResourceQuota", "bss-quota")["spec"]["hard"]

    def test_the_quota_holds_the_namespace_at_its_most(self):
        for docs in (self.base, self.local):
            needed = manifests.quota_needed(docs)
            hard = self.quota(docs)
            for key, value in needed.items():
                self.assertGreaterEqual(manifests.quantity(hard[key]), value, key)

    def test_a_larger_workload_needs_a_larger_quota(self):
        docs = copy.deepcopy(self.local)
        self.deployment("worker", docs)["spec"]["replicas"] = 12
        needed = manifests.quota_needed(docs)
        hard = self.quota(docs)
        self.assertTrue(any(manifests.quantity(hard[key]) < value for key, value in needed.items()))

    def test_the_quota_counts_the_largest_init_container(self):
        spec = {
            "containers": [{"resources": {"requests": {"cpu": "100m", "memory": "64Mi"}}}],
            "initContainers": [{"resources": {"requests": {"cpu": "1", "memory": "32Mi"}}}],
        }
        found = manifests.pod_resources(spec)
        self.assertEqual(found["requests.cpu"], 1.0)
        self.assertEqual(found["requests.memory"], 64 * 2**20)
        self.assertEqual(found["limits.cpu"], 0)

    def test_every_container_fits_the_limit_range(self):
        (limits,) = manifests.find(self.local, "LimitRange", "bss-limits")["spec"]["limits"]
        self.assertEqual(limits["type"], "Container")
        for key in ("default", "defaultRequest"):
            self.assertLessEqual(
                manifests.quantity(limits[key]["memory"]),
                manifests.quantity(limits["max"]["memory"]),
            )
        biggest = {"cpu": 0.0, "memory": 0.0}
        for _, spec in manifests.pod_specs(self.local):
            for container in spec.get("initContainers", []) + spec["containers"]:
                for resource in biggest:
                    value = manifests.quantity(container["resources"]["limits"][resource])
                    biggest[resource] = max(biggest[resource], value)
        database = manifests.find(self.local, "Cluster", "bss-db")["spec"]["resources"]["limits"]
        for resource, cap in limits["max"].items():
            self.assertLessEqual(biggest[resource], manifests.quantity(cap), resource)
            self.assertLessEqual(manifests.quantity(database[resource]), manifests.quantity(cap))

    def test_the_database_may_use_the_cpus_the_load_test_stack_gives_it(self):
        """#806: at a limit of 2 CPUs the database was throttled in every period of the daily
        run under the 1x peak and had no headroom left: 503s, then a liveness kill. The
        load-test stack's database has its whole cpuset."""
        stack = yaml.safe_load((ROOT / "compose.loadtest.yaml").read_text())["services"]["lt-db"]
        first, last = stack["cpuset"].split(":-")[1].rstrip("}").split("-")
        self.assertNotIn("cpus", stack)
        database = manifests.find(self.local, "Cluster", "bss-db")["spec"]["resources"]["limits"]
        self.assertGreaterEqual(manifests.quantity(database["cpu"]), int(last) - int(first) + 1)

    def test_the_database_memory_limit_covers_every_connection_it_allows(self):
        """#914: at 3 GiB the kernel killed PostgreSQL under an API overload, with 103
        connections of about 16 MiB beside 1.2 GiB of shared memory."""
        for docs in (self.base, self.local):
            database = manifests.find(docs, "Cluster", "bss-db")["spec"]["resources"]["limits"]
            needed = manifests.database_memory_needed(docs)
            self.assertGreater(needed, manifests.quantity("3Gi"))
            self.assertGreaterEqual(manifests.quantity(database["memory"]), needed)

    def test_the_database_memory_follows_its_settings(self):
        docs = copy.deepcopy(self.local)
        parameters = manifests.find(docs, "Cluster", "bss-db")["spec"]["postgresql"]["parameters"]
        parameters.update(shared_buffers="1GB", max_connections="160", maintenance_work_mem="256MB")
        needed = manifests.database_memory_needed(docs)
        parameters["max_connections"] = "170"
        more = manifests.database_memory_needed(docs)
        self.assertEqual(more - needed, 10 * manifests.CONNECTION_MEMORY)
        parameters["shared_buffers"] = "2GB"
        self.assertGreater(manifests.database_memory_needed(docs), more + 2**30)

    def test_postgresql_memory_settings(self):
        self.assertEqual(manifests.setting_bytes("1GB"), 2**30)
        self.assertEqual(manifests.setting_bytes("256MB"), 256 * 2**20)
        self.assertEqual(manifests.setting_bytes("64kB"), 64 * 2**10)

    def test_quantities(self):
        self.assertEqual(manifests.quantity("250m"), 0.25)
        self.assertEqual(manifests.quantity("2"), 2.0)
        self.assertEqual(manifests.quantity("3Gi"), 3 * 2**30)
        self.assertEqual(manifests.quantity("64Mi"), 64 * 2**20)


class ServiceAccountTests(Rendered):
    def test_every_workload_has_its_own_service_account_without_a_token(self):
        accounts = {d["metadata"]["name"]: d for d in self.local if d["kind"] == "ServiceAccount"}
        used = {}
        for name, spec in manifests.pod_specs(self.local):
            with self.subTest(name):
                account = spec.get("serviceAccountName")
                self.assertNotIn(account, (None, "default"))
                self.assertNotIn(account, used, f"shared with {used.get(account)}")
                used[account] = name
                self.assertFalse(spec["automountServiceAccountToken"])
                self.assertIn(account, accounts)
                self.assertIs(accounts[account]["automountServiceAccountToken"], False)
        self.assertEqual(set(accounts), set(used), "an account no workload uses")

    def test_nothing_is_bound_to_the_accounts(self):
        kinds = {d["kind"] for d in self.local}
        self.assertFalse(kinds & {"Role", "RoleBinding", "ClusterRole", "ClusterRoleBinding"})


class NetworkPolicyTests(Rendered):
    def setUp(self):
        self.policies = [d for d in self.local if d["kind"] == "NetworkPolicy"]

    def test_everything_is_denied_unless_allowed(self):
        deny = manifests.find(self.local, "NetworkPolicy", "default-deny")["spec"]
        self.assertEqual(deny, {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]})

    def test_every_pod_is_selected_by_its_own_policy_in_both_directions(self):
        pods = [
            (f"{d['kind']}/{d['metadata']['name']}", d["spec"]["template"]["metadata"]["labels"])
            for d in self.local
            if d["kind"] in ("Deployment", "Job")
        ]
        pods.append(("Cluster/bss-db", netcheck.PEERS["db"].endpoint.labels))
        for name, labels in pods:
            with self.subTest(name):
                own = [
                    p
                    for p in self.policies
                    if p["spec"]["podSelector"]
                    and manifests.selects(p["spec"]["podSelector"], labels)
                ]
                self.assertEqual(len(own), 1, [p["metadata"]["name"] for p in own])
                self.assertEqual(own[0]["spec"]["policyTypes"], ["Ingress", "Egress"])

    def test_the_policies_allow_exactly_the_netcheck_table(self):
        for path in netcheck.PATHS:
            source, target = netcheck.PEERS[path.source], netcheck.PEERS[path.target]
            with self.subTest(f"{path.source} -> {path.target}:{path.port}"):
                allowed = manifests.network_allows(
                    self.local, source.endpoint, target.endpoint, path.port, path.protocol
                )
                self.assertEqual(allowed, path.allowed)

    def test_with_the_traces_profile_bss_reaches_tempo_and_nothing_else_changes(self):
        """#937: the component's policy and Tempo's own allow exactly TRACING_PATHS beside
        PATHS; without the component nothing in bss has the path."""
        kustomize = lab.tool("kustomize")
        on = manifests.render_with(manifests.LOCAL, [manifests.TRACING], kustomize)
        on += manifests.render(manifests.K8S / "traces" / "policy", kustomize)
        for path in netcheck.PATHS + netcheck.TRACING_PATHS:
            source, target = netcheck.PEERS[path.source], netcheck.PEERS[path.target]
            with self.subTest(f"{path.source} -> {path.target}:{path.port}"):
                found = manifests.network_allows(
                    on, source.endpoint, target.endpoint, path.port, path.protocol
                )
                self.assertEqual(found, path.allowed)
        tempo = netcheck.PEERS["tempo"].endpoint
        grafana = manifests.Endpoint("monitoring", {"app.kubernetes.io/name": "grafana"})
        self.assertTrue(manifests.network_allows(on, grafana, tempo, 3200))
        api = netcheck.PEERS["api"].endpoint
        self.assertFalse(manifests.network_allows(on, api, tempo, 3200))  # sends, never reads
        self.assertFalse(manifests.network_allows(self.local, api, tempo, 4318))

    def test_only_api_the_workers_and_the_migration_job_reach_the_database(self):
        database = netcheck.PEERS["db"].endpoint
        for name, _spec in manifests.pod_specs(self.local):
            kind, _, short = name.partition("/")
            labels = manifests.find(self.local, kind, short)["spec"]["template"]["metadata"][
                "labels"
            ]
            source = manifests.Endpoint("bss", labels)
            with self.subTest(name):
                self.assertEqual(
                    manifests.network_allows(self.local, source, database, 5432),
                    labels["app.kubernetes.io/component"]
                    in ("api", "worker", "billing-worker", "migrate"),
                )

    def test_without_the_policies_everything_is_open(self):
        docs = [d for d in self.local if d["kind"] != "NetworkPolicy"]
        web, database = netcheck.PEERS["web"].endpoint, netcheck.PEERS["db"].endpoint
        self.assertTrue(manifests.network_allows(docs, web, database, 5432))

    def test_the_evaluator_reads_selectors_ports_and_ip_blocks(self):
        self.assertTrue(
            manifests.selects(
                {"matchExpressions": [{"key": "a", "operator": "In", "values": ["1"]}]}, {"a": "1"}
            )
        )
        self.assertFalse(
            manifests.selects(
                {"matchExpressions": [{"key": "a", "operator": "DoesNotExist"}]}, {"a": "1"}
            )
        )
        self.assertTrue(manifests.port_matches([{"port": 1000, "endPort": 1010}], 1005, "TCP"))
        self.assertFalse(manifests.port_matches([{"port": 53, "protocol": "UDP"}], 53, "TCP"))
        block = {"ipBlock": {"cidr": "10.0.0.0/8", "except": ["10.1.0.0/16"]}}
        self.assertTrue(
            manifests.peer_matches(block, "bss", manifests.Endpoint(None, {}, "10.2.0.1"))
        )
        self.assertFalse(
            manifests.peer_matches(block, "bss", manifests.Endpoint(None, {}, "10.1.0.1"))
        )
        self.assertFalse(manifests.peer_matches(block, "bss", manifests.Endpoint("bss", {})))
        # a podSelector alone means the policy's own namespace
        self.assertFalse(
            manifests.peer_matches({"podSelector": {}}, "bss", manifests.Endpoint("other", {}))
        )


if __name__ == "__main__":
    unittest.main()
