// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC165} from "./interfaces/IERC165.sol";
import {IERC721, IERC721Receiver} from "./interfaces/IERC721.sol";
import {IERC2981} from "./interfaces/IERC2981.sol";

/**
 * @title ChainlabNFT
 * @notice A small ERC-721 with on-chain metadata, a supply cap and an
 * EIP-2981 royalty, written to be read.
 *
 * UNAUDITED TEACHING CONTRACT. Not audited, not upgradeable, devnet only. A
 * real collection needs an audit, a legal review of what the token promises,
 * and a decision about where metadata lives. See contracts/README.md.
 *
 * The token id is a counter starting at 1, so the ids are predictable and the
 * supply cap is a hard "sold out" boundary. Metadata is a base URI plus the id,
 * which is the usual shape; nothing here pins anything to IPFS for you.
 */
contract ChainlabNFT is IERC165, IERC721, IERC2981 {
    string public name;
    string public symbol;
    address public owner;
    address public creator;
    uint256 public immutable maxSupply;
    uint256 public totalMinted;
    uint256 public royaltyBps;
    string public baseURI;

    mapping(uint256 => address) private _owners;
    mapping(address => uint256) public balanceOf;
    mapping(uint256 => address) private _approved;
    mapping(address => mapping(address => bool)) private _operatorApprovals;

    event MetadataUpdated(string baseURI);

    modifier onlyOwner() {
        require(msg.sender == owner, "not the owner");
        _;
    }

    constructor(
        string memory name_,
        string memory symbol_,
        uint256 maxSupply_,
        uint256 royaltyBps_,
        string memory baseURI_
    ) {
        require(maxSupply_ > 0, "supply is zero");
        require(royaltyBps_ <= 1000, "royalty above 10%");
        name = name_;
        symbol = symbol_;
        maxSupply = maxSupply_;
        royaltyBps = royaltyBps_;
        baseURI = baseURI_;
        owner = msg.sender;
        creator = msg.sender;
    }

    // -- minting ----------------------------------------------------------
    /// @notice Mint the next id to *to*. Reverts once the cap is reached.
    function mint(address to) external onlyOwner returns (uint256 tokenId) {
        require(to != address(0), "mint to zero address");
        require(totalMinted < maxSupply, "sold out");
        tokenId = ++totalMinted;
        _owners[tokenId] = to;
        balanceOf[to] += 1;
        emit Transfer(address(0), to, tokenId);
    }

    function setBaseURI(string calldata baseURI_) external onlyOwner {
        baseURI = baseURI_;
        emit MetadataUpdated(baseURI_);
    }

    /// @notice baseURI + decimal token id. Empty baseURI means no metadata yet.
    function tokenURI(uint256 tokenId) external view returns (string memory) {
        require(_owners[tokenId] != address(0), "no such token");
        return string.concat(baseURI, _toString(tokenId));
    }

    // -- ERC-721 ----------------------------------------------------------
    function ownerOf(uint256 tokenId) public view returns (address) {
        address holder = _owners[tokenId];
        require(holder != address(0), "no such token");
        return holder;
    }

    function approve(address to, uint256 tokenId) external {
        address holder = ownerOf(tokenId);
        require(msg.sender == holder || isApprovedForAll(holder, msg.sender), "not allowed");
        _approved[tokenId] = to;
        emit Approval(holder, to, tokenId);
    }

    function getApproved(uint256 tokenId) external view returns (address) {
        ownerOf(tokenId);
        return _approved[tokenId];
    }

    function setApprovalForAll(address operator, bool approved) external {
        require(operator != msg.sender, "approve self");
        _operatorApprovals[msg.sender][operator] = approved;
        emit ApprovalForAll(msg.sender, operator, approved);
    }

    function isApprovedForAll(address holder, address operator) public view returns (bool) {
        return _operatorApprovals[holder][operator];
    }

    function transferFrom(address from, address to, uint256 tokenId) public {
        require(from == ownerOf(tokenId), "wrong owner");
        require(to != address(0), "transfer to zero address");
        require(
            msg.sender == from || isApprovedForAll(from, msg.sender) || msg.sender == _approved[tokenId],
            "not allowed"
        );
        delete _approved[tokenId];
        balanceOf[from] -= 1;
        balanceOf[to] += 1;
        _owners[tokenId] = to;
        emit Transfer(from, to, tokenId);
    }

    function safeTransferFrom(address from, address to, uint256 tokenId) external {
        safeTransferFrom(from, to, tokenId, "");
    }

    function safeTransferFrom(address from, address to, uint256 tokenId, bytes memory data) public {
        transferFrom(from, to, tokenId);
        if (to.code.length > 0) {
            try IERC721Receiver(to).onERC721Received(msg.sender, from, tokenId, data) returns (bytes4 ret) {
                require(ret == IERC721Receiver.onERC721Received.selector, "receiver refused");
            } catch {
                revert("receiver refused");
            }
        }
    }

    // -- EIP-2981 ---------------------------------------------------------
    function royaltyInfo(uint256 tokenId, uint256 salePrice)
        external
        view
        returns (address receiver, uint256 royaltyAmount)
    {
        ownerOf(tokenId);
        return (creator, (salePrice * royaltyBps) / 10000);
    }

    // -- ERC-165 ----------------------------------------------------------
    function supportsInterface(bytes4 interfaceId) external pure returns (bool) {
        return interfaceId == 0x01ffc9a7 // ERC-165
            || interfaceId == 0x80ac58cd // ERC-721
            || interfaceId == 0x5b5e139f // ERC-721 Metadata
            || interfaceId == 0x2a55205a; // EIP-2981
    }

    function _toString(uint256 value) private pure returns (string memory) {
        if (value == 0) {
            return "0";
        }
        uint256 temp = value;
        uint256 digits;
        while (temp != 0) {
            digits++;
            temp /= 10;
        }
        bytes memory buffer = new bytes(digits);
        while (value != 0) {
            digits -= 1;
            buffer[digits] = bytes1(uint8(48 + (value % 10)));
            value /= 10;
        }
        return string(buffer);
    }
}
