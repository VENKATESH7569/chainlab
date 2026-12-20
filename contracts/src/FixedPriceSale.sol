// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC721} from "./interfaces/IERC721.sol";

/**
 * @title FixedPriceSale
 * @notice The simplest honest sale: one price for every token, the seller
 * deposits the token into this contract, a buyer pays exactly the price and
 * gets it, or the seller takes it back.
 *
 * UNAUDITED TEACHING CONTRACT. Devnet only. See contracts/README.md.
 *
 * This is deliberately not a mint-and-sell-a-ticket contract: it never mints,
 * it only moves a token that already exists. That keeps the money path small
 * enough to read, which is the only defensible thing to say about unaudited
 * code that handles value.
 */
contract FixedPriceSale {
    IERC721 public immutable nft;
    uint256 public immutable price;
    address public immutable seller;
    uint256 public listedCount;

    mapping(uint256 => bool) public listed;

    event Listed(uint256 indexed tokenId, uint256 price);
    event Sold(uint256 indexed tokenId, address indexed buyer, uint256 price);
    event Cancelled(uint256 indexed tokenId);

    constructor(address nft_, uint256 price_) {
        require(nft_ != address(0), "nft is the zero address");
        require(price_ > 0, "price is zero");
        nft = IERC721(nft_);
        price = price_;
        seller = msg.sender;
    }

    /// @notice Deposit one token at the fixed price. The sale needs approval
    /// for this contract first (`setApprovalForAll` or `approve`).
    function list(uint256 tokenId) external {
        require(msg.sender == seller, "not the seller");
        require(!listed[tokenId], "already listed");
        require(nft.ownerOf(tokenId) == msg.sender, "wrong owner");
        require(
            nft.isApprovedForAll(msg.sender, address(this)) || nft.getApproved(tokenId) == address(this),
            "sale not approved"
        );
        listed[tokenId] = true;
        listedCount += 1;
        nft.transferFrom(msg.sender, address(this), tokenId);
        emit Listed(tokenId, price);
    }

    /// @notice Buy one listed token for exactly the price.
    function buy(uint256 tokenId) external payable {
        require(listed[tokenId], "not listed");
        require(msg.value == price, "wrong payment");
        listed[tokenId] = false;
        listedCount -= 1;
        nft.transferFrom(address(this), msg.sender, tokenId);
        (bool paid, ) = payable(seller).call{value: msg.value}("");
        require(paid, "payment failed");
        emit Sold(tokenId, msg.sender, price);
    }

    /// @notice Take an unsold token back. Only the seller.
    function cancel(uint256 tokenId) external {
        require(msg.sender == seller, "not the seller");
        require(listed[tokenId], "not listed");
        listed[tokenId] = false;
        listedCount -= 1;
        nft.transferFrom(address(this), seller, tokenId);
        emit Cancelled(tokenId);
    }
}
