#!/usr/bin/env bash
# Install ffmpeg on a GitHub runner. A stuck package mirror took 10 to 26
# minutes of a job four times (run 40481499908 and three more), so each attempt
# is cut after 75 s (a good one takes about 20 s; `-k 10` for an apt that
# ignores SIGTERM), and a failed first attempt is repeated once on
# archive.ubuntu.com instead of the image's default azure mirror. Two attempts
# stay under the workflow step's 3 minute limit, which is the backstop.
set -eu

opts="-o Acquire::Retries=3 -o Acquire::http::Timeout=20"

mirrors() {
  grep -rhoE 'https?://[^/ ]+' /etc/apt/sources.list /etc/apt/sources.list.d/ 2>/dev/null | sort -u | tr '\n' ' ' || true
}

apt_install() {
  timeout -k 10 75 sh -c "sudo apt-get $opts update && sudo apt-get $opts install -y ffmpeg"
}

before=$(mirrors)
echo "apt mirrors: $before"
apt_install || {
  echo "::warning::apt failed on $before, retrying on archive.ubuntu.com"
  sudo sed -i 's|azure\.archive\.ubuntu\.com|archive.ubuntu.com|g' \
    /etc/apt/sources.list /etc/apt/sources.list.d/*.sources || true
  after=$(mirrors)
  echo "apt mirrors: $after"
  [ "$after" != "$before" ] || echo "::warning::the mirror did not change, the retry uses the same one"
  apt_install
}
