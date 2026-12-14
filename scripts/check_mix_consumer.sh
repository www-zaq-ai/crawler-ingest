#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/consumer"
cp -- "$root/tests/fixtures/sample.pdf" "$work/input.pdf"
export CRAWLER_INGEST_CACHE_DIR="$work/cache"
export MIX_ENV=prod
unset CRAWLER_INGEST_MANIFEST_SHA256 CRAWLER_INGEST_ARCHIVE CRAWLER_INGEST_ARCHIVE_SHA256

if [[ "$1" == --git ]]; then
  export CRAWLER_INGEST_TEST_REPOSITORY="$2"
  export CRAWLER_INGEST_TEST_TAG="$3"
  export CRAWLER_INGEST_TEST_MANIFEST_SHA256="$4"
  export EXPECTED_CRAWLER_VERSION="${3#v}"
else
  unset CRAWLER_INGEST_TEST_REPOSITORY
  export CRAWLER_INGEST_TEST_WRAPPER="$root"
  export EXPECTED_CRAWLER_VERSION="$(cat "$root/version.txt")"
  archive=$(realpath "$1")
  cp -- "$archive" "$work/candidate.tar.gz"
  export CRAWLER_INGEST_ARCHIVE="$work/candidate.tar.gz"
  export CRAWLER_INGEST_ARCHIVE_SHA256="$(cut -d ' ' -f1 "$archive.sha256")"
fi

cat > "$work/consumer/mix.exs" <<'ELIXIR'
defmodule CandidateConsumer.MixProject do
  use Mix.Project

  def project do
    [app: :candidate_consumer, version: "0.1.0", deps: [crawler_dependency()]]
  end

  defp crawler_dependency do
    case System.get_env("CRAWLER_INGEST_TEST_REPOSITORY") do
      nil ->
        {:crawler_ingest, path: System.fetch_env!("CRAWLER_INGEST_TEST_WRAPPER")}

      repository ->
        {:crawler_ingest,
         github: repository,
         tag: System.fetch_env!("CRAWLER_INGEST_TEST_TAG"),
         system_env: [
           {"CRAWLER_INGEST_MANIFEST_SHA256", System.fetch_env!("CRAWLER_INGEST_TEST_MANIFEST_SHA256")}
         ]}
    end
  end
end
ELIXIR

cd "$work/consumer"
mix deps.get
mix deps.compile crawler_ingest
if [[ -n "${CRAWLER_INGEST_ARCHIVE:-}" ]]; then rm "$CRAWLER_INGEST_ARCHIVE"; fi
mix deps.clean crawler_ingest --build
mix deps.compile crawler_ingest
mix release
mv _build/prod/rel/candidate_consumer "$work/relocated release"
cd "$work"
rm -rf consumer cache
export CRAWLER_INGEST_ARCHIVE=/missing/archive
export CRAWLER_INGEST_CACHE_DIR=/missing/cache
export CRAWLER_INGEST_TEST_INPUT="$work/input.pdf"
export CRAWLER_INGEST_TEST_OUTPUT="$work/output.md"
"$work/relocated release/bin/candidate_consumer" eval '
  {:ok, executable} = CrawlerIngest.executable_path()
  options = [env: [{"PATH", "/no-host-path"}]]
  {version, 0} = System.cmd(executable, ["--version"], options)
  true = String.trim(version) == "crawler-ingest #{System.fetch_env!("EXPECTED_CRAWLER_VERSION")}"
  input = System.fetch_env!("CRAWLER_INGEST_TEST_INPUT")
  output = System.fetch_env!("CRAWLER_INGEST_TEST_OUTPUT")
  {_, 0} = System.cmd(executable, ["pdf-to-md", input, output], options)
  true = String.contains?(File.read!(output), "Boundary Fixture")
  IO.write(version)
'
