defmodule CrawlerIngest do
  @moduledoc "Resolves the crawler-ingest executable installed at dependency build time."

  @doc "Returns the installed executable path, or an error when installation is missing."
  @spec executable_path() :: {:ok, Path.t()} | {:error, :enoent}
  def executable_path do
    with priv when is_list(priv) <- :code.priv_dir(:crawler_ingest),
         bundles <- Path.join(to_string(priv), "crawler-ingest"),
         {:ok, contents} <- File.read(Path.join(bundles, "active")),
         digest <- String.trim(contents),
         true <- Regex.match?(~r/\A[0-9a-f]{64}\z/, digest),
         executable <- Path.join([bundles, digest, "crawler-ingest"]),
         ^executable <- System.find_executable(executable) do
      {:ok, executable}
    else
      _ -> {:error, :enoent}
    end
  end
end
