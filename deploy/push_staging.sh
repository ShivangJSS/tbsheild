#!/bin/zsh
# Sends the backend and the web pages to the staging server as one release. remote_release.sh then installs it there:
# backup, database update, new files, restart and check, with the previous files put back if the new version does not start.
# The release runs on the server by itself, so a dropped SSH connection does not leave it half done.
# The server keeps its own .env, database, uploads and virtual environment; nothing of the prototype (/reach/) is touched.
set -e
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain)" ] || { echo "Commit the changes first, so what is on staging is always a known version."; exit 1; }
VERSION=$(git rev-parse --short HEAD)

again() { for i in 1 2 3 4 5; do "$@" && return 0; echo "connection problem, trying again ($i)"; sleep 4; done; return 1; }
# The exact committed files go up as one archive into a new folder. rsync on a Mac is not used: Apple's version can skip
# a changed file that has the same size and time. The archive's checksum is compared before it is unpacked.
PKG=$(mktemp -d); trap 'rm -rf "$PKG"' EXIT
git archive --format=tar.gz -o "$PKG/r.tgz" HEAD backend web deploy/htaccess deploy/remote_release.sh
SUM=$(shasum -a 256 "$PKG/r.tgz" | cut -d' ' -f1)
upload() {
  ssh istage "cat > ~/tbshield-app/next.tgz" < "$PKG/r.tgz" && ssh istage "set -e; cd ~/tbshield-app; echo '$SUM  next.tgz' | sha256sum -c --quiet
    flock -n .release.lock true || { echo 'another release is running'; exit 1; }
    rm -rf next; mkdir next; tar -xzf next.tgz -C next; mv next/deploy/htaccess next/web/.htaccess; mv next/deploy/remote_release.sh next/; rm -f next.tgz"
}
again upload

RUN="$VERSION-$(date +%s)"
# mkdir makes sure the same run is never started twice, even if the first reply was lost
again ssh istage "cd ~/tbshield-app && mkdir -p run/releases && { mkdir run/releases/$RUN 2>/dev/null || exit 0; } && { setsid nohup bash -c 'bash next/remote_release.sh > run/releases/$RUN/log 2>&1; echo \$? > run/releases/$RUN/code' </dev/null >/dev/null 2>&1 & }"
echo "Release $VERSION started on the server"
CODE=""
for i in {1..120}; do
  CODE=$(ssh istage "cat ~/tbshield-app/run/releases/$RUN/code 2>/dev/null" || true)
  [ -n "$CODE" ] && break
  sleep 3
done
again ssh istage "cat ~/tbshield-app/run/releases/$RUN/log"
case "$CODE" in
  0) again ssh istage "echo '$VERSION' > ~/tbshield-app/run/version"; echo "Staging is now on $VERSION" ;;
  "") echo "No result yet. Look at ~/tbshield-app/run/releases/$RUN/log on the server before doing anything else."; exit 9 ;;
  *) echo "Release $VERSION was NOT installed (code $CODE)"; exit "$CODE" ;;
esac
