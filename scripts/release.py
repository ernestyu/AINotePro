#!/usr/bin/env python3
"""Publish the accepted AINotePro main snapshot; never upload to AnkiWeb."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import zipfile

REPO = "ernestyu/AINotePro"
VERSION = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
ROOT_FILES = {"__init__.py", "manifest.json", "user_files/README.txt", "LICENSE",
              "THIRD_PARTY_NOTICES.md", "PRIVACY.md", "PRIVACY.zh-CN.md"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(*args, data=None, env=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True,
                          env=env).stdout


def git(*args):
    return run("git", *args).decode().strip()


def gh(*args):
    return run("gh", *args).decode().strip()


def refs(prefix):
    return dict(line.split(" ", 1) for line in git(
        "for-each-ref", "--format=%(refname) %(objectname)", prefix).splitlines())


def remote_refs():
    return {ref: sha for sha, ref in (line.split("\t") for line in
            git("ls-remote", "--refs", "origin").splitlines())}


def ancestor(old, new):
    result = subprocess.run(["git", "merge-base", "--is-ancestor", old, new])
    require(result.returncode in (0, 1), "Cannot verify commit ancestry.")
    return result.returncode == 0


def version_tuple(tag):
    match = VERSION.fullmatch(tag)
    require(match, "Expected a stable version such as v1.3.3.")
    return tuple(map(int, match.groups()))


def entries(commit, filtered=True):
    result = {}
    for record in run("git", "ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
        if not record:
            continue
        header, raw_path = record.split(b"\t", 1)
        mode, kind, sha = header.split()
        path = raw_path.decode("utf-8")
        parts = path.lower().split("/")
        allowed = path in ROOT_FILES or path.startswith(("ainotepro/", "libs/"))
        excluded = (any(p in {"logs", "__pycache__", "user_data", "user_files", ".git",
                             "local_models", "venv", ".venv"} for p in parts[:-1])
                    or parts[-1] in {".ds_store", "meta.json", "user_config.json",
                                     "credentials.json", "secrets.json", ".env"}
                    or parts[-1].startswith(".env.")
                    or parts[-1].endswith((".bak", ".pyc", ".pyo", ".log", ".ankiaddon")))
        if filtered and (not allowed or (excluded and path not in ROOT_FILES)):
            continue
        require(kind == b"blob" and mode in (b"100644", b"100755"),
                f"Unexpected non-regular file in distribution: {path}")
        result[path] = (mode, sha)
    if filtered:
        require(ROOT_FILES <= result.keys() and
                all(any(p.startswith(d) for p in result) for d in ("ainotepro/", "libs/")),
                "Distribution allowlist is incomplete.")
    return result


def orphan(commit):
    return git("rev-list", "--count", commit) == "1"


def safe_old_branch(ref, sha, head, remote):
    if ancestor(sha, head):
        return True
    if ref.startswith("refs/heads/addon/"):
        tag = ref.removeprefix("refs/heads/addon/")
        if VERSION.fullmatch(tag) and "refs/tags/" + tag in remote:
            source = git("rev-parse", "refs/tags/" + tag + "^{commit}")
            return orphan(sha) and entries(sha, False) == entries(source)
    return False


def build_distribution(source, tag, branch, tmp):
    files = entries(source)
    index_env = dict(os.environ, GIT_INDEX_FILE=str(tmp / "index"))
    run("git", "read-tree", "--empty", env=index_env)
    records = b"".join(mode + b" " + sha + b"\t" + p.encode() + b"\0"
                       for p, (mode, sha) in files.items())
    run("git", "update-index", "-z", "--index-info", data=records, env=index_env)
    tree = run("git", "write-tree", env=index_env).decode().strip()
    commit = git("commit-tree", tree, "-m", f"AINotePro {tag} distribution")
    git("branch", branch, commit)
    return commit


def release_info(tag):
    data = gh("api", "--paginate", f"repos/{REPO}/releases?per_page=100", "--jq",
              f'.[] | select(.tag_name == "{tag}")')
    return json.loads(data) if data else None


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_assets(info, paths, tmp, allow_missing=False):
    assets = {asset["name"]: asset for asset in info["assets"]}
    missing = []
    for path in paths:
        asset = assets.get(path.name)
        if asset is None:
            require(allow_missing, f"Published release lacks {path.name}.")
            missing.append(path)
            continue
        require(asset["state"] == "uploaded", f"Incomplete asset: {path.name}")
        expected = "sha256:" + sha256(path)
        actual = asset.get("digest")
        if not actual:
            with tempfile.TemporaryDirectory(dir=tmp) as download:
                gh("release", "download", info["tag_name"], "--repo", REPO,
                   "--pattern", path.name, "--dir", download)
                actual = "sha256:" + sha256(Path(download) / path.name)
        require(actual == expected, f"Existing asset differs: {path.name}; not overwriting it.")
    return missing


def publish(tag, paths, tmp):
    info = release_info(tag)
    if info is None:
        args = ["release", "create", tag, "--repo", REPO, "--verify-tag", "--draft",
                "--title", f"AINotePro {tag}"]
        changelog = Path("changelog.md").read_text(encoding="utf-8")
        match = re.search(r"(?m)^## " + re.escape(tag) + r"(?=\s|$)[^\n]*\n(.*?)(?=^## |\Z)",
                          changelog, re.S | re.M)
        if match and match.group(1).strip():
            notes = tmp / "notes.md"
            notes.write_text(match.group(1).strip() + "\n", encoding="utf-8")
            args += ["--notes-file", str(notes)]
        else:
            previous = [t for t in git("tag", "--merged", "HEAD").splitlines()
                        if VERSION.fullmatch(t) and version_tuple(t) < version_tuple(tag)]
            history = (max(previous, key=version_tuple) + "..HEAD") if previous else "HEAD"
            notes = tmp / "notes.md"
            notes.write_text("## Changes\n\n" + git("log", "--no-merges", "--format=- %s", history)
                             + "\n\nInstall the .ankiaddon file in Anki and restart. Back up user_files first.\n",
                             encoding="utf-8")
            args += ["--notes-file", str(notes)]
        print(gh(*args), flush=True)
        for attempt in range(10):
            info = release_info(tag)
            if info is not None:
                break
            if attempt < 9:
                time.sleep(2)
        require(info is not None, "New release is not visible yet; rerun the same version.")
    require(info and not info["prerelease"], "Expected a stable GitHub release.")
    for path in verify_assets(info, paths, tmp, allow_missing=info["draft"]):
        print(f"Uploading {path.name}", flush=True)
        gh("release", "upload", tag, str(path), "--repo", REPO)
    info = release_info(tag)
    verify_assets(info, paths, tmp)
    if info["draft"]:
        gh("release", "edit", tag, "--repo", REPO, "--draft=false", "--latest")
    info = release_info(tag)
    require(info and not info["draft"], "Release is not published.")
    verify_assets(info, paths, tmp)
    return info["html_url"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="Stable version, e.g. v1.3.3")
    parser.add_argument("--dry-run", action="store_true", help="Read-only preflight; no publication")
    args = parser.parse_args()
    tag = args.version
    number = version_tuple(tag)
    branch = "addon/" + tag
    branch_ref, tag_ref = "refs/heads/" + branch, "refs/tags/" + tag
    require(not any(k in os.environ for k in ("GIT_INDEX_FILE", "GIT_DIR", "GIT_WORK_TREE")),
            "Run without Git index/worktree overrides.")
    os.chdir(git("rev-parse", "--show-toplevel"))
    require(git("rev-parse", "--is-shallow-repository") == "false", "Use a full Git clone.")
    root = Path.cwd()
    require(git("symbolic-ref", "--short", "HEAD") == "main", "Run on main.")
    require(not git("status", "--porcelain", "--untracked-files=all"), "Working tree must be clean.")
    accepted_urls = {f"https://github.com/{REPO}{s}" for s in ("", ".git")} | {
        f"git@github.com:{REPO}{s}" for s in ("", ".git")} | {
        f"ssh://git@github.com/{REPO}{s}" for s in ("", ".git")}
    require(git("config", "--get-all", "remote.origin.url") in accepted_urls,
            "origin must point to the official AINotePro repository.")
    push_url = subprocess.run(["git", "config", "--get-all", "remote.origin.pushurl"],
                              capture_output=True, text=True)
    require(push_url.returncode == 1 or (push_url.returncode == 0 and
            push_url.stdout.strip() in accepted_urls), "Unexpected origin push URL.")
    require(gh("api", f"repos/{REPO}", "--jq", ".permissions.push") == "true",
            "GitHub CLI must have repository write access (gh auth login).")
    if not args.dry_run:
        git("fetch", "--prune", "--tags", "origin", "+refs/heads/*:refs/remotes/origin/*")
    remote = remote_refs()
    local = refs("refs/heads")
    tags = refs("refs/tags")
    head = local["refs/heads/main"]
    require(ancestor(remote["refs/heads/main"], head), "main is behind or diverged; pull/reconcile first.")
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    current = "v" + manifest["version"]
    require(number >= version_tuple(current), "Version downgrade refused.")
    for ref, sha in remote.items():
        if ref.startswith("refs/tags/") and ref in tags:
            require(tags[ref] == sha, f"Conflicting tag: {ref}")
    for ref in set(tags) | set(remote):
        if ref.startswith("refs/tags/") and VERSION.fullmatch(ref[10:]):
            require(version_tuple(ref[10:]) <= number, f"Newer tag already exists: {ref}")
    if tag_ref in remote:
        require(tags.get(tag_ref) == remote[tag_ref], "Fetch the existing tag before resuming.")
    if tag_ref in tags:
        require(git("cat-file", "-t", tag_ref) == "tag" and
                git("rev-parse", tag_ref + "^{commit}") == head and current == tag,
                "Existing tag does not identify this exact main version; never rewrite it.")
    else:
        require(release_info(tag) is None, "A release already exists without the matching tag.")
    if branch_ref in local and branch_ref in remote:
        require(local[branch_ref] == remote[branch_ref], "Current distribution branch differs locally/remotely.")
    existing = local.get(branch_ref) or remote.get(branch_ref)
    if existing:
        require(tag_ref in tags and orphan(existing) and entries(existing, False) == entries(head),
                "Existing distribution does not match the tagged main snapshot.")
    keep = {"refs/heads/main", branch_ref}
    old_local = {r: s for r, s in local.items() if r not in keep}
    old_remote = {r: s for r, s in remote.items() if r.startswith("refs/heads/") and r not in keep}
    occupied = {line[7:] for line in git("worktree", "list", "--porcelain").splitlines()
                if line.startswith("branch ")}
    require(not occupied.intersection(old_local), "An obsolete branch is checked out in another worktree.")
    for ref, sha in list(old_local.items()) + list(old_remote.items()):
        require(safe_old_branch(ref, sha, head, remote), f"Refusing to delete unique work: {ref} ({sha})")
    entries(head)
    paths = [root / f"AINotePro-{tag}.ankiaddon", root / "SHA256SUMS.txt"]
    for path in paths:
        git("check-ignore", "-q", "--", path.name)
        require(not path.is_symlink() and (not path.exists() or path.is_file()), f"Unsafe output path: {path}")
    print(f"Release {current} -> {tag}; source {head}; output {paths[0]}", flush=True)
    print("Branches to remove after successful publication: " + ", ".join(sorted(set(old_local) | set(old_remote))), flush=True)
    if args.dry_run:
        print("Dry run passed. No commits, tags, uploads or branch deletions performed.")
        return
    if current != tag:
        manifest["version"] = tag[1:]
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        git("add", "--", "manifest.json")
        git("commit", "-m", f"Release {tag}", "--", "manifest.json")
        head = git("rev-parse", "HEAD")
    if tag_ref not in tags:
        git("tag", "-a", tag, head, "-m", f"AINotePro {tag}")
    with tempfile.TemporaryDirectory(prefix="ainotepro-release-") as temp:
        tmp = Path(temp)
        dist = existing or build_distribution(head, tag, branch, tmp)
        if existing and branch_ref not in local:
            git("branch", branch, dist)
        require(orphan(dist) and entries(dist, False) == entries(head), "Distribution verification failed.")
        archive = tmp / paths[0].name
        git("archive", "--format=zip", "--output=" + str(archive), dist)
        with zipfile.ZipFile(archive) as z:
            names = [entry.filename for entry in z.infolist() if not entry.is_dir()]
            require(len(names) == len(set(names)) and set(names) == entries(dist, False).keys(),
                    "Archive contains missing, duplicate or unexpected files.")
            require(z.testzip() is None and json.loads(z.read("manifest.json"))["version"] == tag[1:],
                    "Archive integrity or version check failed.")
        paths[0].write_bytes(archive.read_bytes())
        paths[1].write_text(f"{sha256(paths[0])}  {paths[0].name}\n", encoding="utf-8")
        print("Pushing source, annotated tag and orphan distribution branch", flush=True)
        git("push", "--atomic", "origin", "refs/heads/main:refs/heads/main",
            tag_ref + ":" + tag_ref, branch_ref + ":" + branch_ref)
        url = publish(tag, paths, tmp)
    # Do not delete anything until both release assets are verified and published.
    now = {r: s for r, s in remote_refs().items() if r.startswith("refs/heads/")}
    require(now == {**old_remote, "refs/heads/main": head, branch_ref: dist},
            "Remote branches changed during publication; rerun after inspecting them.")
    if old_remote:
        leases = [f"--force-with-lease={ref}:{sha}" for ref, sha in old_remote.items()]
        git("push", "--atomic", *leases, "origin", *(":" + ref for ref in old_remote))
    for ref, sha in old_local.items():
        require(refs("refs/heads").get(ref) == sha, f"Local branch changed: {ref}")
        git("branch", "-D", "--", ref[11:])
    git("fetch", "--prune", "origin", "+refs/heads/*:refs/remotes/origin/*")
    final = remote_refs()
    require({r: s for r, s in final.items() if r.startswith("refs/heads/")} ==
            {"refs/heads/main": head, branch_ref: dist}, "Unexpected final remote branches.")
    require(refs("refs/heads") == {"refs/heads/main": head, branch_ref: dist},
            "Unexpected final local branches.")
    require(final.get(tag_ref) == git("rev-parse", tag_ref), "Remote tag mismatch.")
    require(not git("status", "--porcelain", "--untracked-files=all"), "Working tree is not clean.")
    print(f"Published {tag}\nSource: {head}\nDistribution: {dist}\nPackage: {paths[0]}\n"
          f"SHA256: {sha256(paths[0])}\nRelease: {url}\nAnkiWeb upload remains manual.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, OSError, ValueError, KeyError) as exc:
        print(f"Release stopped: {exc}\nInspect git status and rerun the same version after resolving the error. "
              "Existing tags/releases are not overwritten.", file=sys.stderr)
        sys.exit(1)
