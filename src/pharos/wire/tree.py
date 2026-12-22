"""Addresses in the routing tree.

The coordinator is the root with address 1.  ``fanout[d]`` is the number of children a node of depth
``d`` may have.  Addresses are handed out depth first, so every node owns a contiguous range: itself
followed by the ranges of its children.
"""

ROOT = 1
GROUPS = (0xFFFD, 0xFFFC, 0xFFFF)      # addresses that reach every node


def span(fanout, depth):
    """Size of the address range owned by one node of ``depth``."""
    size = 1
    for level in range(len(fanout) - 1, depth - 1, -1):
        size = 1 + fanout[level] * size
    return size


def child_address(fanout, parent, parent_depth, index):
    return parent + 1 + index * span(fanout, parent_depth + 1)


def child_index(fanout, parent, parent_depth, address):
    """Index of the direct child with this address, or None."""
    step = span(fanout, parent_depth + 1)
    offset = address - parent - 1
    if offset < 0 or offset % step or offset // step >= fanout[parent_depth]:
        return None
    return offset // step


def first_hop(fanout, target, start=ROOT, start_depth=0):
    """Direct child of ``start`` whose range contains ``target``, or None."""
    step = span(fanout, start_depth + 1)
    offset = target - start - 1
    if offset < 0 or offset // step >= fanout[start_depth]:
        return None
    return start + 1 + offset // step * step


def depth_count(fanout):
    """Number of levels including the root."""
    levels = 1
    for width in fanout:
        if not width:
            break
        levels += 1
    return levels


def first_data_slot(fanout):
    """Every node that can have children owns one beacon slot per block; data follows 8 slots later."""
    nodes, total = 1, 0
    for width in fanout[:depth_count(fanout) - 1]:
        total += nodes
        nodes *= width
    return total + 8


def parent(fanout, address):
    """Address of the node one level above ``address`` (the root for its direct children), or None."""
    above, depth = ROOT, 0
    while depth < len(fanout) and fanout[depth]:
        below = first_hop(fanout, address, above, depth)
        if below is None:
            return None
        if below == address:
            return above
        above, depth = below, depth + 1
    return None
