// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/**
 * @title ChainlabMultiToken
 * @notice A small ERC-1155: many token ids in one contract, each with its own
 * supply, plus batch transfers.
 *
 * UNAUDITED TEACHING CONTRACT. Devnet only. See contracts/README.md.
 *
 * Batch minting and batch transfers are the point of this standard: a game with
 * a hundred item types is one contract and one approval, not a hundred. The
 * receiver hook is checked for contract recipients so a transfer into a
 * contract that cannot handle tokens fails loudly instead of stranding them.
 */
contract ChainlabMultiToken {
    string public uri;
    address public owner;
    uint256 public immutable maxSupplyPerId;

    mapping(uint256 => mapping(address => uint256)) private _balances;
    /// @notice Total minted per id, which is what the supply cap applies to.
    mapping(uint256 => uint256) public minted;
    mapping(address => mapping(address => bool)) private _operatorApprovals;

    event TransferSingle(
        address indexed operator, address indexed from, address indexed to, uint256 id, uint256 value
    );
    event TransferBatch(
        address indexed operator, address indexed from, address indexed to, uint256[] ids, uint256[] values
    );
    event ApprovalForAll(address indexed account, address indexed operator, bool approved);
    event URI(string value, uint256 indexed id);

    modifier onlyOwner() {
        require(msg.sender == owner, "not the owner");
        _;
    }

    constructor(string memory uri_, uint256 maxSupplyPerId_) {
        require(maxSupplyPerId_ > 0, "supply is zero");
        uri = uri_;
        maxSupplyPerId = maxSupplyPerId_;
        owner = msg.sender;
    }

    // -- minting ----------------------------------------------------------
    function mint(address to, uint256 id, uint256 amount) external onlyOwner {
        require(to != address(0), "mint to zero address");
        require(amount > 0, "amount is zero");
        require(minted[id] + amount <= maxSupplyPerId, "sold out");
        minted[id] += amount;
        _balances[id][to] += amount;
        emit TransferSingle(msg.sender, address(0), to, id, amount);
    }

    function mintBatch(address to, uint256[] calldata ids, uint256[] calldata amounts) external onlyOwner {
        require(ids.length == amounts.length, "length mismatch");
        require(ids.length > 0, "empty batch");
        for (uint256 index = 0; index < ids.length; index++) {
            require(to != address(0), "mint to zero address");
            require(amounts[index] > 0, "amount is zero");
            require(minted[ids[index]] + amounts[index] <= maxSupplyPerId, "sold out");
            minted[ids[index]] += amounts[index];
            _balances[ids[index]][to] += amounts[index];
        }
        emit TransferBatch(msg.sender, address(0), to, ids, amounts);
    }

    function setURI(string calldata uri_) external onlyOwner {
        uri = uri_;
        emit URI(uri_, 0);
    }

    // -- ERC-1155 ---------------------------------------------------------
    function balanceOf(address account, uint256 id) public view returns (uint256) {
        require(account != address(0), "zero address");
        return _balances[id][account];
    }

    function balanceOfBatch(address[] calldata accounts, uint256[] calldata ids)
        external
        view
        returns (uint256[] memory balances)
    {
        require(accounts.length == ids.length, "length mismatch");
        balances = new uint256[](accounts.length);
        for (uint256 index = 0; index < accounts.length; index++) {
            balances[index] = balanceOf(accounts[index], ids[index]);
        }
    }

    function setApprovalForAll(address operator, bool approved) external {
        require(operator != msg.sender, "approve self");
        _operatorApprovals[msg.sender][operator] = approved;
        emit ApprovalForAll(msg.sender, operator, approved);
    }

    function isApprovedForAll(address account, address operator) public view returns (bool) {
        return _operatorApprovals[account][operator];
    }

    function safeTransferFrom(address from, address to, uint256 id, uint256 value, bytes calldata data) external {
        require(msg.sender == from || isApprovedForAll(from, msg.sender), "not allowed");
        require(to != address(0), "transfer to zero address");
        require(_balances[id][from] >= value, "balance too low");
        unchecked {
            _balances[id][from] -= value;
        }
        _balances[id][to] += value;
        emit TransferSingle(msg.sender, from, to, id, value);
        _checkReceiver(from, to, id, value, data);
    }

    function safeBatchTransferFrom(
        address from,
        address to,
        uint256[] calldata ids,
        uint256[] calldata values,
        bytes calldata data
    ) external {
        require(msg.sender == from || isApprovedForAll(from, msg.sender), "not allowed");
        require(to != address(0), "transfer to zero address");
        require(ids.length == values.length, "length mismatch");
        for (uint256 index = 0; index < ids.length; index++) {
            require(_balances[ids[index]][from] >= values[index], "balance too low");
            unchecked {
                _balances[ids[index]][from] -= values[index];
            }
            _balances[ids[index]][to] += values[index];
        }
        emit TransferBatch(msg.sender, from, to, ids, values);
    }

    function _checkReceiver(address from, address to, uint256 id, uint256 value, bytes memory data) private {
        if (to.code.length > 0) {
            try IERC1155Receiver(to).onERC1155Received(msg.sender, from, id, value, data) returns (bytes4 ret) {
                require(ret == IERC1155Receiver.onERC1155Received.selector, "receiver refused");
            } catch {
                revert("receiver refused");
            }
        }
    }

    function supportsInterface(bytes4 interfaceId) external pure returns (bool) {
        return interfaceId == 0x01ffc9a7 // ERC-165
            || interfaceId == 0xd9b67a26; // ERC-1155
    }
}

interface IERC1155Receiver {
    function onERC1155Received(address operator, address from, uint256 id, uint256 value, bytes calldata data)
        external
        returns (bytes4);
}
