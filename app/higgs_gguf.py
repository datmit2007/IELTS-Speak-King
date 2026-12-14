"""Supply exact tensor shapes for the pinned legacy Higgs Studio GGUF."""
import shutil
import struct


def align(value):
    # The legacy checkpoint uses GGUF's default 32-byte alignment.
    return (value + 31) // 32 * 32


def upgrade_studio_checkpoint(checkpoint):
    temporary = checkpoint.with_suffix('.metal.tmp')
    try:
        with checkpoint.open('rb') as source:
            def read(layout):
                layout = struct.Struct('<' + layout)
                return layout.unpack(source.read(layout.size))

            def string():
                length, = read('Q')
                if length > 1024 * 1024:
                    raise ValueError('Unexpected string length in the Higgs checkpoint.')
                return source.read(length)

            if source.read(4) != b'GGUF':
                raise ValueError('Invalid Higgs GGUF checkpoint.')
            version, tensors, entries = read('IQQ')
            if version != 3 or not 0 < tensors < 10000 or entries != 6:
                raise ValueError('Unexpected Higgs Studio checkpoint layout.')
            metadata_start = source.tell()
            architecture = names = ranks = None
            for _ in range(entries):
                key = string()
                kind, = read('I')
                if kind == 8:
                    value = string()
                    if key == b'general.architecture':
                        architecture = value
                elif key == b'audiocpp.format_version' and kind == 4:
                    if read('I') != (1,):
                        raise ValueError('Unsupported Higgs tensor metadata version.')
                elif kind == 9 and key in (b'audiocpp.tensor_names', b'audiocpp.tensor_ranks'):
                    item_kind, length = read('IQ')
                    if length != tensors:
                        raise ValueError('Incomplete Higgs tensor metadata.')
                    if key == b'audiocpp.tensor_names' and item_kind == 8:
                        names = [string() for _ in range(length)]
                    elif key == b'audiocpp.tensor_ranks' and item_kind == 5:
                        ranks = read(f'{length}i')
                    else:
                        raise ValueError('Unexpected Higgs tensor metadata.')
                else:
                    raise ValueError('Unexpected metadata in the legacy Higgs checkpoint.')

            if architecture != b'higgs_tts' or names is None or ranks is None:
                raise ValueError('Unexpected legacy Higgs tensor metadata.')
            metadata_end = source.tell()
            shapes = []
            for rank in ranks:
                string()
                physical_rank, = read('I')
                if not 0 <= rank <= 4 or not 0 <= physical_rank <= 4:
                    raise ValueError('Invalid Higgs tensor rank.')
                dimensions = read(f'{physical_rank}Q')
                read('IQ')  # The tensor type and data-relative offset are preserved.
                if any(size <= 0 for size in dimensions) or any(size != 1 for size in dimensions[rank:]):
                    raise ValueError('Invalid Higgs tensor dimensions.')
                # Older GGUF writers omit singleton dimensions at the end of the physical shape.
                shapes.extend((dimensions + (1,) * max(0, rank - physical_rank))[:rank][::-1])

            tensors_end = source.tell()
            source.seek(metadata_start)
            metadata = source.read(metadata_end - metadata_start)
            descriptors = source.read(tensors_end - metadata_end)
            data_start = align(tensors_end)
            if shutil.disk_usage(checkpoint.parent).free < checkpoint.stat().st_size + 65536:
                raise ValueError('There is not enough free space to prepare Higgs for Metal.')
            source.seek(data_start)
            key = b'audiocpp.tensor_shapes'
            with temporary.open('xb') as target:
                target.write(b'GGUF' + struct.pack('<IQQ', version, tensors, entries + 1))
                target.write(metadata)
                target.write(struct.pack('<Q', len(key)) + key)
                target.write(struct.pack('<IIQ', 9, 11, len(shapes)))
                target.write(struct.pack(f'<{len(shapes)}q', *shapes))
                target.write(descriptors)
                target.write(bytes(align(target.tell()) - target.tell()))
                shutil.copyfileobj(source, target, length=8 * 1024 * 1024)
        temporary.replace(checkpoint)
    except (struct.error, EOFError) as error:
        raise ValueError('The legacy Higgs checkpoint is incomplete.') from error
    finally:
        temporary.unlink(missing_ok=True)
