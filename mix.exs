defmodule CrawlerIngest.MixProject do
  use Mix.Project

  def project do
    [
      app: :crawler_ingest,
      version: "version.txt" |> Path.expand(__DIR__) |> File.read!() |> String.trim(),
      elixir: "~> 1.17",
      compilers: [:crawler_ingest] ++ Mix.compilers()
    ]
  end

  def application do
    [extra_applications: [:inets, :ssl]]
  end
end

defmodule Mix.Tasks.Compile.CrawlerIngest do
  use Mix.Task.Compiler

  @impl true
  def run(_args) do
    if Mix.env() != :test do
      Code.require_file("mix_tasks/archive.exs", __DIR__)
      Code.require_file("mix_tasks/installer.exs", __DIR__)

      apply(CrawlerIngest.Installer, :install!, [
        Mix.Project.config()[:version],
        Path.join(Mix.Project.app_path(), "priv")
      ])
    end

    {:ok, []}
  end
end
