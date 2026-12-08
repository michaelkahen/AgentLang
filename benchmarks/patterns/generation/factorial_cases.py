"""New held-out shipment reports; not used for the archived study or card design."""

import json

SCHEMA = ('Read a JSON list from stdin. Each shipment has id (unique string), zone (string), '
          'state ("sent", "queued", or "cancelled"), and weight (positive integer). '
          'Print one JSON value. Source must work for empty input.')
PROMPTS = {
    'zone_totals': f'{SCHEMA} Return an object mapping each zone to total weight of sent shipments. '
                   'Omit zones with no sent shipments.',
    'queue_order': f'{SCHEMA} Return the list of queued shipment IDs sorted by weight descending, '
                   'then by ID ascending for ties.',
    'zone_leaders': f'{SCHEMA} Return an object mapping each zone to its heaviest non-cancelled '
                    'shipment ID. Break ties by the first shipment in input order. Omit empty zones.',
    'large_cancellations': f'{SCHEMA} Return the list of cancelled shipment IDs with weight at least '
                          '10, in input order.',
}
BATCH = tuple(PROMPTS)  # A natural batch: four separate reports on the same kind of data.

# Independent, hand-specified oracles. In the multiplier below every ID changes but the order
# and all other fields repeat, so the expected changes follow directly from these values.
BASE = [('b', 'west', 'queued', 8), ('a', 'west', 'queued', 8), ('f', 'east', 'sent', 12),
        ('g', 'west', 'sent', 3), ('c', 'west', 'cancelled', 10), ('d', 'east', 'cancelled', 9),
        ('e', 'east', 'sent', 2), ('h', 'north', 'queued', 10), ('i', 'south', 'cancelled', 15)]
EXPECTED_BASE = {'zone_totals': {'east': 14, 'west': 3}, 'queue_order': ['h', 'a', 'b'],
                 'zone_leaders': {'west': 'b', 'east': 'f', 'north': 'h'},
                 'large_cancellations': ['c', 'i']}
AUDIT = [('Z', 'é', 'sent', 9), ('a', 'é', 'sent', 9), ('A', '', 'queued', 10),
         ('z', 'é', 'queued', 10), ('Y', '', 'cancelled', 11), ('X', '', 'cancelled', 10)]
EXPECTED_AUDIT = {'zone_totals': {'é': 18}, 'queue_order': ['A', 'z'],
                  'zone_leaders': {'é': 'z', '': 'A'}, 'large_cancellations': ['Y', 'X']}


def prepare(task, variant, _directory):
    if variant == 'base':
        rows, expected = BASE, EXPECTED_BASE[task]
    elif variant == 'edges':
        rows = []
        expected = {} if task in {'zone_totals', 'zone_leaders'} else []
    elif variant == 'audit':
        rows, expected = AUDIT, EXPECTED_AUDIT[task]
    elif variant == 'profile':
        copies = 512
        suffixes = [f'{i:03}' for i in range(copies)]
        rows = [(id_ + s, zone, state, weight) for s in suffixes for id_, zone, state, weight in BASE]
        expected = {
            'zone_totals': {'east': 14 * copies, 'west': 3 * copies},
            'queue_order': [id_ + s for id_ in ('h', 'a', 'b') for s in suffixes],
            'zone_leaders': {'west': 'b000', 'east': 'f000', 'north': 'h000'},
            'large_cancellations': [id_ + s for s in suffixes for id_ in ('c', 'i')],
        }[task]
    else:
        raise ValueError(f'unknown fixture variant {variant!r}')
    records = [{'id': id_, 'zone': zone, 'state': state, 'weight': weight} for id_, zone, state, weight in rows]
    return {'stdin': json.dumps(records).encode('utf-8'), 'expected': expected}
