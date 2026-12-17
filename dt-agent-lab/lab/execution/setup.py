"""Build the WLDT JAR and fetch the explicitly configured sandbox image.

--anonymous-pull bypasses a broken credential helper ONLY for the public image,
using a temporary Docker configuration. Existing credentials are never changed.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from ..adapters.runtime import DT_ROOT
from ..config.configuration import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--anonymous-pull", action="store_true")
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = load_config(args.config)
    subprocess.run(["mvn", "-B", "-ntp", "clean", "package"], cwd=DT_ROOT, check=True)
    command = ["docker", "pull", config["sandbox_image"]]
    if args.anonymous_pull:
        context = json.loads(subprocess.check_output(["docker", "context", "inspect"]))[0]
        with tempfile.TemporaryDirectory(prefix="dt-lab-docker-") as temporary:
            Path(temporary, "config.json").write_text("{}")
            env = dict(os.environ, DOCKER_CONFIG=temporary,
                       DOCKER_HOST=context["Endpoints"]["docker"]["Host"])
            env.pop("DOCKER_CONTEXT", None)
            subprocess.run(command, env=env, check=True)
    else:
        subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
