defmodule CrawlerIngest.Archive do
  @moduledoc false

  @block_size 512
  @root "crawler-ingest"
  @read_size 65_536

  def extract!(archive, destination) do
    File.mkdir!(destination)

    case :file.open(String.to_charlist(archive), [:read, :binary, :raw, :compressed]) do
      {:ok, file} ->
        try do
          links = extract_members(file, destination, [])

          for {path, target} <- links, do: File.ln_s!(target, path)

          for {path, _target} <- links do
            unless File.exists?(path), do: invalid!("broken symbolic link")
          end
        after
          :file.close(file)
        end

      {:error, reason} ->
        raise File.Error, action: "open archive", path: archive, reason: reason
    end
  end

  defp extract_members(file, directory, links) do
    case read!(file, @block_size) do
      <<0::size(@block_size * 8)>> ->
        # The archive ends with two empty records.
        if read!(file, @block_size) != :binary.copy(<<0>>, @block_size),
          do: invalid!("missing end record")

        links

      header ->
        {name, type, mode, size, target} = member!(header)
        parts = member_path!(name, type)
        path = Path.join([directory | parts])

        links =
          case {type, size} do
            {type, size} when type in [0, ?0] ->
              write_member!(file, path, mode, size)
              links

            {?5, 0} ->
              File.mkdir_p!(path)
              links

            {?2, 0} ->
              validate_link!(parts, target)
              [{path, target} | links]

            _ ->
              invalid!("unsupported member type or size")
          end

        extract_members(file, directory, links)
    end
  end

  defp member!(header) do
    <<name::binary-size(100), mode::binary-size(8), _owners::binary-size(16),
      size::binary-size(12), _mtime::binary-size(12), checksum::binary-size(8), type,
      link::binary-size(100), "ustar\0", "00", _fields::binary-size(80), prefix::binary-size(155),
      _padding::binary-size(12)>> = header

    <<before::binary-size(148), _::binary-size(8), after_checksum::binary>> = header
    expected = Enum.sum(:binary.bin_to_list(before <> "        " <> after_checksum))
    if octal!(checksum) != expected, do: invalid!("bad member header checksum")

    full_name =
      case field(prefix) do
        "" -> field(name)
        prefix -> prefix <> "/" <> field(name)
      end

    {full_name, type, octal!(mode), octal!(size), field(link)}
  rescue
    MatchError -> invalid!("expected a USTAR member")
  end

  defp member_path!(name, type) do
    name = if type == ?5, do: String.trim_trailing(name, "/"), else: name

    case String.split(name, "/") do
      [@root] when type == ?5 ->
        [@root]

      [@root | [_ | _] = parts] ->
        unless Enum.all?(parts, &safe_segment?/1), do: invalid!("unsafe member path")
        [@root | parts]

      _ ->
        invalid!("member is outside #{@root}/")
    end
  end

  defp validate_link!(member, target) do
    # Leading '..' components can walk back to the bundle root. Once the
    # target begins descending, forbid '..' so chained links cannot escape.
    {up, down} = target |> String.split("/") |> Enum.split_while(&(&1 == ".."))

    unless length(up) < length(member) - 1 and down != [] and Enum.all?(down, &safe_segment?/1),
      do: invalid!("unsafe symbolic link")
  end

  defp safe_segment?(part),
    do: part not in ["", ".", ".."] and String.valid?(part) and not String.contains?(part, "\\")

  defp write_member!(archive, path, mode, size) do
    # Exclusive writes reject duplicate paths. Links are created after all
    # regular files, so no member can ever write through an archive link.
    File.mkdir_p!(Path.dirname(path))

    File.open!(path, [:write, :binary, :exclusive], fn file ->
      copy_bytes!(archive, file, size)
    end)

    File.chmod!(path, if(Bitwise.band(mode, 0o111) == 0, do: 0o644, else: 0o755))
    padding = rem(@block_size - rem(size, @block_size), @block_size)
    if padding > 0, do: read!(archive, padding)
  end

  defp copy_bytes!(_, _, 0), do: :ok

  defp copy_bytes!(archive, file, remaining) do
    size = min(remaining, @read_size)
    :ok = IO.binwrite(file, read!(archive, size))
    copy_bytes!(archive, file, remaining - size)
  end

  defp read!(file, size) do
    case :file.read(file, size) do
      {:ok, bytes} when byte_size(bytes) == size -> bytes
      _ -> invalid!("truncated archive")
    end
  end

  defp field(bytes), do: bytes |> :binary.split(<<0>>) |> hd()

  defp octal!(bytes) do
    case bytes |> field() |> String.trim() |> Integer.parse(8) do
      {value, ""} when value >= 0 -> value
      _ -> invalid!("invalid header number")
    end
  end

  defp invalid!(reason), do: raise(ArgumentError, "invalid crawler-ingest archive: #{reason}")
end
