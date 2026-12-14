defmodule CrawlerIngest.InstallerTest do
  use ExUnit.Case, async: false

  alias CrawlerIngest.{Archive, Installer}

  @version "0.1.0"

  setup do
    root = Path.join(System.tmp_dir!(), "crawler-installer-#{System.unique_integer([:positive])}")
    File.mkdir!(root)
    target = Installer.target!()
    cache = Path.join(root, "cache")
    name = "crawler-ingest-v#{@version}-#{target}.tar.gz"

    with_env("CRAWLER_INGEST_CACHE_DIR", cache)
    with_env("CRAWLER_INGEST_ARCHIVE", nil)
    with_env("CRAWLER_INGEST_ARCHIVE_SHA256", nil)
    with_env("CRAWLER_INGEST_MANIFEST_SHA256", nil)
    on_exit(fn -> File.rm_rf!(root) end)

    %{root: root, target: target, cache: cache, name: name}
  end

  test "installs a verified archive concurrently and reuses the offline cache", context do
    archive = bundle(context)
    verified_candidate(archive)
    priv = Path.join(context.root, "priv")

    tasks =
      for _ <- 1..3,
          do: Task.async(fn -> Installer.install!(@version, priv) end)

    Enum.each(tasks, &assert(Task.await(&1, 10_000) == :ok))

    active = Path.join(priv, "crawler-ingest/active") |> File.read!() |> String.trim()
    installed = Path.join([priv, "crawler-ingest", active])
    assert {"fixture CLI\n", 0} = System.cmd(Path.join(installed, "crawler-ingest"), [])
    assert File.read!(Path.join(installed, "_internal/alias")) == "real data"

    File.rm!(archive)
    offline_priv = Path.join(context.root, "offline")
    assert :ok = Installer.install!(@version, offline_priv)
    assert File.read!(Path.join(offline_priv, "crawler-ingest/active")) == active <> "\n"
  end

  test "rejects missing manifests and unavailable candidate files", context do
    priv = Path.join(context.root, "priv")

    assert_raise RuntimeError, ~r/CRAWLER_INGEST_MANIFEST_SHA256/, fn ->
      Installer.install!(@version, priv, &unexpected_download/2)
    end

    System.put_env("CRAWLER_INGEST_ARCHIVE", Path.join(context.root, "missing.tar.gz"))
    System.put_env("CRAWLER_INGEST_ARCHIVE_SHA256", String.duplicate("0", 64))
    assert_raise File.CopyError, fn -> Installer.install!(@version, priv) end
    refute File.exists?(Path.join(priv, "crawler-ingest/active"))
  end

  test "downloads and verifies the pinned manifest and archive, then rebuilds offline", context do
    archive = bundle(context)
    checksums = manifest(context, archive)
    System.put_env("CRAWLER_INGEST_MANIFEST_SHA256", sha256(checksums))

    download =
      fixture_download(%{"checksums.txt" => checksums, context.name => File.read!(archive)})

    priv = Path.join(context.root, "priv")
    assert :ok = Installer.install!(@version, priv, download)
    assert_receive {:download, "checksums.txt"}
    assert_receive {:download, name}
    assert name == context.name

    digest = sha256(File.read!(archive))
    assert File.read!(Path.join(priv, "crawler-ingest/active")) == digest <> "\n"
    offline_priv = Path.join(context.root, "offline")
    assert :ok = Installer.install!(@version, offline_priv, &unexpected_download/2)
    assert File.read!(Path.join(offline_priv, "crawler-ingest/active")) == digest <> "\n"

    cached_manifest =
      Path.join([context.cache, @version, "manifests", sha256(checksums), "checksums.txt"])

    File.write!(cached_manifest, "damaged cache")
    assert :ok = Installer.install!(@version, offline_priv, download)
    assert_receive {:download, "checksums.txt"}
    refute_receive {:download, _}
    assert File.read!(cached_manifest) == checksums
  end

  test "rejects the wrong manifest before requesting the archive", context do
    archive = bundle(context)
    checksums = manifest(context, archive)
    System.put_env("CRAWLER_INGEST_MANIFEST_SHA256", sha256(checksums))

    download = fixture_download(%{"checksums.txt" => checksums <> "modified\n"})
    priv = Path.join(context.root, "priv")

    assert_raise RuntimeError, ~r/SHA-256 verification failed for checksums\.txt/, fn ->
      Installer.install!(@version, priv, download)
    end

    assert_receive {:download, "checksums.txt"}
    refute_receive {:download, _}
    refute File.exists?(priv)
  end

  test "rejects a pinned manifest missing archives or containing duplicate entries", context do
    archive = bundle(context)
    checksums = manifest(context, archive)
    [entry | remaining] = String.split(checksums, "\n", trim: true)
    missing_entry = Enum.join(remaining, "\n") <> "\n"

    for {invalid, message} <- [
          {missing_entry, ~r/missing archives/},
          {checksums <> entry <> "\n", ~r/duplicate checksum/}
        ] do
      System.put_env("CRAWLER_INGEST_MANIFEST_SHA256", sha256(invalid))
      download = fixture_download(%{"checksums.txt" => invalid})

      assert_raise RuntimeError, message, fn ->
        Installer.install!(@version, Path.join(context.root, "priv"), download)
      end

      assert_receive {:download, "checksums.txt"}
    end

    refute_receive {:download, _}
  end

  test "reports unsupported platforms without attempting a download" do
    assert_raise RuntimeError, ~r/does not support/, fn ->
      Installer.target!({:unix, :darwin}, "x86_64-apple-darwin")
    end

    assert_raise RuntimeError, ~r/does not support/, fn ->
      Installer.target!({:win32, :nt}, "x86_64-pc-win32")
    end
  end

  test "rejects an archive whose SHA-256 differs before extracting", context do
    archive = bundle(context)
    verified_candidate(archive)
    File.write!(archive, "damaged")
    priv = Path.join(context.root, "priv")

    assert_raise RuntimeError, ~r/SHA-256 verification failed/, fn ->
      Installer.install!(@version, priv)
    end

    refute File.exists?(Path.join(priv, "crawler-ingest/active"))
  end

  test "rejects a released archive whose bytes do not match the verified manifest", context do
    archive = bundle(context)
    checksums = manifest(context, archive)
    System.put_env("CRAWLER_INGEST_MANIFEST_SHA256", sha256(checksums))

    download =
      fixture_download(%{"checksums.txt" => checksums, context.name => "corrupt archive"})

    priv = Path.join(context.root, "priv")

    assert_raise RuntimeError, ~r/SHA-256 verification failed for crawler-ingest-v/, fn ->
      Installer.install!(@version, priv, download)
    end

    refute File.exists?(Path.join(priv, "crawler-ingest/active"))
  end

  test "rejects relative traversal, absolute names and links out of the bundle", context do
    input = Path.join(context.root, "source")
    File.write!(input, "not outside")

    for name <- ["../outside", "/absolute", "crawler-ingest/../outside"] do
      archive = Path.join(context.root, "bad-#{System.unique_integer([:positive])}.tar.gz")

      :ok =
        :erl_tar.create(
          String.to_charlist(archive),
          [{String.to_charlist(name), String.to_charlist(input)}],
          [:compressed]
        )

      assert_raise ArgumentError, ~r/invalid crawler-ingest archive/, fn ->
        Archive.extract!(archive, archive <> ".out")
      end
    end

    archive = bundle(context, "../../escaped")

    assert_raise ArgumentError, ~r/unsafe symbolic link/, fn ->
      Archive.extract!(archive, archive <> ".out")
    end
  end

  defp bundle(context, link \\ "data") do
    root = Path.join(context.root, "input")
    internal = Path.join(root, "_internal")
    File.mkdir_p!(internal)
    executable = Path.join(root, "crawler-ingest")
    File.write!(executable, "#!/bin/sh\necho 'fixture CLI'\n")
    File.chmod!(executable, 0o755)
    File.write!(Path.join(root, "release.txt"), "#{@version}\n#{context.target}\n")
    File.write!(Path.join(internal, "data"), "real data")
    File.ln_s!(link, Path.join(internal, "alias"))

    archive = Path.join(context.root, context.name)

    :ok =
      :erl_tar.create(
        String.to_charlist(archive),
        [{~c"crawler-ingest", String.to_charlist(root)}],
        [:compressed]
      )

    archive
  end

  defp verified_candidate(path) do
    System.put_env("CRAWLER_INGEST_ARCHIVE", path)
    System.put_env("CRAWLER_INGEST_ARCHIVE_SHA256", sha256(File.read!(path)))
  end

  defp manifest(context, archive) do
    Enum.map_join(~w(linux-arm64-gnu linux-x86_64-gnu macos-arm64), fn target ->
      fixture =
        if target == context.target, do: File.read!(archive), else: "fixture for #{target}"

      "#{sha256(fixture)}  crawler-ingest-v#{@version}-#{target}.tar.gz\n"
    end)
  end

  defp fixture_download(files) do
    fn url, path ->
      prefix = "https://github.com/www-zaq-ai/crawler-ingest/releases/download/v#{@version}/"
      name = String.replace_prefix(url, prefix, "")
      send(self(), {:download, name})
      File.write!(path, Map.fetch!(files, name))
    end
  end

  defp unexpected_download(url, _path), do: flunk("unexpected download #{url}")

  defp sha256(content), do: :crypto.hash(:sha256, content) |> Base.encode16(case: :lower)

  defp with_env(name, value) do
    old = System.get_env(name)
    if value, do: System.put_env(name, value), else: System.delete_env(name)
    on_exit(fn -> if old, do: System.put_env(name, old), else: System.delete_env(name) end)
  end
end
