defmodule CrawlerIngest.Installer do
  @moduledoc false
  alias CrawlerIngest.Archive

  @repository "https://github.com/www-zaq-ai/crawler-ingest"
  @sha256 ~r/\A[0-9a-f]{64}\z/
  @targets ~w(linux-arm64-gnu linux-x86_64-gnu macos-arm64)

  def install!(version, priv, download \\ &download!/2) do
    target = target!()
    name = "crawler-ingest-v#{version}-#{target}.tar.gz"
    release_url = "#{@repository}/releases/download/v#{version}"
    cache = Path.join(cache_root(), version)
    {digest, acquire_archive} = asset_source!(version, name, cache, release_url, download)
    root = Path.join(priv, "crawler-ingest")
    destination = Path.join(root, digest)
    File.mkdir_p!(root)

    unless valid_bundle?(destination, version, target) do
      archive =
        verify_and_cache!(Path.join([cache, target, digest]), name, digest, acquire_archive)

      with_temp_directory(root, fn scratch ->
        Archive.extract!(archive, Path.join(scratch, "unpacked"))
        bundle = Path.join(scratch, "unpacked/crawler-ingest")

        unless valid_bundle?(bundle, version, target),
          do: raise("crawler-ingest archive has an invalid executable or release metadata")

        case File.rename(bundle, destination) do
          :ok ->
            :ok

          {:error, reason} when reason in [:eexist, :enotempty] ->
            unless valid_bundle?(destination, version, target),
              do:
                raise(
                  "invalid crawler-ingest installation at #{destination}; clean and rebuild the dependency"
                )

          {:error, reason} ->
            raise File.Error, action: "install bundle", path: destination, reason: reason
        end
      end)
    end

    with_temp_directory(root, fn scratch ->
      pointer = Path.join(scratch, "active")
      File.write!(pointer, digest <> "\n")
      File.rename!(pointer, Path.join(root, "active"))
    end)
  end

  def target!(
        os \\ :os.type(),
        architecture \\ List.to_string(:erlang.system_info(:system_architecture))
      ) do
    case {os, String.split(architecture, "-")} do
      {{:unix, :darwin}, [cpu | _]} when cpu in ["aarch64", "arm64"] -> "macos-arm64"
      {{:unix, :linux}, ["x86_64" | _]} -> linux_target!("x86_64", architecture)
      {{:unix, :linux}, ["aarch64" | _]} -> linux_target!("arm64", architecture)
      _ -> raise "crawler-ingest does not support #{inspect(os)} #{architecture}"
    end
  end

  defp linux_target!(cpu, architecture) do
    # Detect the running libc instead of trusting the Erlang build triple.
    case System.find_executable("getconf") do
      nil ->
        raise "crawler-ingest needs getconf to detect Linux libc at build time"

      getconf ->
        case System.cmd(getconf, ["GNU_LIBC_VERSION"], stderr_to_stdout: true) do
          {"glibc " <> version, 0} ->
            [major, minor | _] =
              version |> String.trim() |> String.split(".") |> Enum.map(&String.to_integer/1)

            if {major, minor} < {2, 39},
              do:
                raise(
                  "crawler-ingest requires glibc 2.39 or newer (found #{String.trim(version)})"
                )

            "linux-#{cpu}-gnu"

          _ ->
            raise "crawler-ingest requires glibc on Linux (#{architecture})"
        end
    end
  end

  defp asset_source!(version, name, cache, release_url, download) do
    pin = env("CRAWLER_INGEST_MANIFEST_SHA256")
    archive = env("CRAWLER_INGEST_ARCHIVE")
    archive_digest = env("CRAWLER_INGEST_ARCHIVE_SHA256")

    cond do
      pin && (archive || archive_digest) ->
        raise "configure either a pinned crawler-ingest release manifest or a local candidate archive"

      pin ->
        validate_digest!(pin, "CRAWLER_INGEST_MANIFEST_SHA256")
        manifest_folder = Path.join([cache, "manifests", pin])

        manifest =
          verify_and_cache!(manifest_folder, "checksums.txt", pin, fn destination ->
            download.("#{release_url}/checksums.txt", destination)
          end)

        digest = manifest_digests!(manifest, version) |> Map.fetch!(name)
        {digest, &download.("#{release_url}/#{name}", &1)}

      archive && archive_digest ->
        validate_digest!(archive_digest, "CRAWLER_INGEST_ARCHIVE_SHA256")
        {archive_digest, &File.cp!(Path.expand(archive), &1)}

      archive || archive_digest ->
        raise "a crawler-ingest candidate requires CRAWLER_INGEST_ARCHIVE and CRAWLER_INGEST_ARCHIVE_SHA256"

      true ->
        raise "set CRAWLER_INGEST_MANIFEST_SHA256 to the pinned SHA-256 of the release checksums.txt " <>
                "in the consumer's Mix dependency environment, or configure a local candidate archive"
    end
  end

  defp manifest_digests!(manifest, version) do
    expected_names = for target <- @targets, do: "crawler-ingest-v#{version}-#{target}.tar.gz"

    digests =
      for line <- File.stream!(manifest), reduce: %{} do
        entries ->
          case String.split(line) do
            [digest, name] ->
              unless name in expected_names,
                do: raise("unexpected crawler-ingest archive #{name} for release v#{version}")

              validate_digest!(digest, "checksum for #{name}")

              if Map.has_key?(entries, name),
                do: raise("duplicate checksum in checksums.txt for #{name}")

              Map.put(entries, name, digest)

            _ ->
              raise "invalid crawler-ingest checksums.txt entry for release v#{version}"
          end
      end

    unless map_size(digests) == length(expected_names),
      do: raise("crawler-ingest checksums.txt is missing archives for release v#{version}")

    digests
  end

  defp env(name) do
    case System.get_env(name) do
      "" -> nil
      value -> value
    end
  end

  defp validate_digest!(digest, name) do
    unless Regex.match?(@sha256, digest), do: raise("invalid SHA-256 in #{name}")
  end

  defp cache_root do
    (env("CRAWLER_INGEST_CACHE_DIR") || :filename.basedir(:user_cache, ~c"crawler_ingest"))
    |> to_string()
  end

  defp verify_and_cache!(folder, name, digest, acquire) do
    cached = Path.join(folder, name)
    File.mkdir_p!(folder)

    unless verified?(cached, digest) do
      with_temp_directory(folder, fn scratch ->
        staged = Path.join(scratch, name)
        acquire.(staged)

        unless verified?(staged, digest),
          do: raise("crawler-ingest SHA-256 verification failed for #{name}")

        File.rename!(staged, cached)
      end)
    end

    cached
  end

  defp download!(url, destination) do
    {:ok, _} = Application.ensure_all_started(:inets)
    {:ok, _} = Application.ensure_all_started(:ssl)

    ssl = [
      verify: :verify_peer,
      cacerts: :public_key.cacerts_get(),
      customize_hostname_check: [match_fun: :public_key.pkix_verify_hostname_match_fun(:https)]
    ]

    request = {String.to_charlist(url), [{~c"user-agent", ~c"crawler_ingest Mix installer"}]}
    options = [ssl: ssl, connect_timeout: 15_000, timeout: 600_000]

    case :httpc.request(:get, request, options, stream: String.to_charlist(destination)) do
      {:ok, :saved_to_file} ->
        :ok

      {:ok, {{_version, status, _reason}, _headers, _body}} ->
        raise "crawler-ingest download failed (HTTP #{status}) for #{url}"

      {:error, reason} ->
        raise "crawler-ingest download failed for #{url}: #{inspect(reason)}"
    end
  end

  defp valid_bundle?(bundle, version, target) do
    executable = Path.join(bundle, "crawler-ingest")

    File.read(Path.join(bundle, "release.txt")) == {:ok, "#{version}\n#{target}\n"} and
      match?({:ok, %File.Stat{type: :regular}}, File.lstat(executable)) and
      System.find_executable(executable) == executable and
      File.dir?(Path.join(bundle, "_internal"))
  end

  defp verified?(path, digest) do
    File.regular?(path) and
      path
      |> File.stream!(65_536, [])
      |> Enum.reduce(:crypto.hash_init(:sha256), &:crypto.hash_update(&2, &1))
      |> :crypto.hash_final()
      |> Base.encode16(case: :lower)
      |> Kernel.==(digest)
  end

  defp with_temp_directory(parent, fun) do
    suffix = :crypto.strong_rand_bytes(12) |> Base.url_encode64(padding: false)
    scratch = Path.join(parent, ".tmp-#{suffix}")
    File.mkdir!(scratch)

    try do
      fun.(scratch)
    after
      File.rm_rf!(scratch)
    end
  end
end
