// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// A counter with one owner. Small on purpose: the point is to deploy it on a
/// local devnet through chainlab and read it back, not to be interesting.
contract Counter {
    uint256 public count;
    address public owner;

    event Incremented(address indexed by, uint256 newCount);

    constructor(uint256 start) {
        owner = msg.sender;
        count = start;
    }

    function increment() public {
        count += 1;
        emit Incremented(msg.sender, count);
    }

    function setCount(uint256 value) public {
        require(msg.sender == owner, "only owner");
        count = value;
    }
}
