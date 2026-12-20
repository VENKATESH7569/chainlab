// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/**
 * @title ChainlabToken
 * @notice A small ERC-20, written to be read.
 *
 * UNAUDITED TEACHING CONTRACT. This is example code for the chainlab devnet
 * workflow. It has not been audited, it has no upgrade path, and a bug in it
 * would be somebody else's money if it ever held any. Do not deploy it to a
 * mainnet. See contracts/README.md.
 *
 * Deliberate omissions, so the code stays short enough to check by eye: no
 * hooks, no permit, no owner-change flow, no burning, and minting is capped and
 * owner-only rather than a public sale.
 */
contract ChainlabToken {
    string public name;
    string public symbol;
    uint8 public immutable decimals;
    uint256 public immutable cap;
    address public owner;
    uint256 public totalSupply;

    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    event Transfer(address indexed from, address indexed to, uint256 value);
    event Approval(address indexed owner, address indexed spender, uint256 value);

    modifier onlyOwner() {
        require(msg.sender == owner, "not the owner");
        _;
    }

    constructor(string memory name_, string memory symbol_, uint8 decimals_, uint256 cap_) {
        require(cap_ > 0, "cap is zero");
        name = name_;
        symbol = symbol_;
        decimals = decimals_;
        cap = cap_;
        owner = msg.sender;
    }

    /// @notice Mint new tokens, up to the cap fixed at deployment.
    function mint(address to, uint256 amount) external onlyOwner {
        require(to != address(0), "mint to zero address");
        require(totalSupply + amount <= cap, "cap exceeded");
        totalSupply += amount;
        balanceOf[to] += amount;
        emit Transfer(address(0), to, amount);
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        _transfer(msg.sender, to, amount);
        return true;
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        emit Approval(msg.sender, spender, amount);
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        uint256 allowed = allowance[from][msg.sender];
        require(allowed >= amount, "allowance too low");
        if (allowed != type(uint256).max) {
            allowance[from][msg.sender] = allowed - amount;
        }
        _transfer(from, to, amount);
        return true;
    }

    function _transfer(address from, address to, uint256 amount) private {
        require(to != address(0), "transfer to zero address");
        uint256 balance = balanceOf[from];
        require(balance >= amount, "balance too low");
        unchecked {
            balanceOf[from] = balance - amount;
        }
        balanceOf[to] += amount;
        emit Transfer(from, to, amount);
    }
}
