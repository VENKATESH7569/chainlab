"""Pure-Python primitives needed to sign and address blockchain transactions.

Everything here is implemented from the published specifications and tested
against their published vectors, because the project has no runtime
dependencies. None of it is constant time; it exists to sign development
keys on a machine you control, which is what the project promises.
"""
