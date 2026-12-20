// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC721} from "./interfaces/IERC721.sol";
import {IERC2981} from "./interfaces/IERC2981.sol";

/**
 * @title SimpleMarketplace
 * @notice List an ERC-721 at a price, buy it, cancel it. The seller keeps
 * custody until the sale; the buyer pays the price, of which the creator's
 * EIP-2981 royalty and the marketplace fee are taken before the rest goes to
 * the seller.
 *
 * UNAUDITED TEACHING CONTRACT. Devnet only. See contracts/README.md.
 *
 * The order of operations in `buy` is the part worth reading: the listing is
 * deleted before any external call (checks, effects, interactions), a lock
 * refuses re-entry, and every payment is checked. Royalty is asked of the NFT
 * contract and capped at the price; a collection that reports an absurd royalty
 * cannot drain the sale.
 */
contract SimpleMarketplace {
    uint256 public constant MAX_FEE_BPS = 1000; // 10%

    address public owner;
    address public feeRecipient;
    uint256 public feeBps;
    bool private _locked;

    struct Listing {
        address seller;
        uint96 price;
        bool active;
    }

    mapping(address => mapping(uint256 => Listing)) public listings;

    event Listed(address indexed nft, uint256 indexed tokenId, address indexed seller, uint256 price);
    event Purchased(
        address indexed nft,
        uint256 indexed tokenId,
        address indexed buyer,
        uint256 price,
        uint256 royalty,
        address royaltyReceiver,
        uint256 fee
    );
    event Cancelled(address indexed nft, uint256 indexed tokenId);
    event FeeUpdated(uint256 feeBps, address feeRecipient);

    modifier nonReentrant() {
        require(!_locked, "reentrant call");
        _locked = true;
        _;
        _locked = false;
    }

    modifier onlyOwner() {
        require(msg.sender == owner, "not the owner");
        _;
    }

    constructor(uint256 feeBps_, address feeRecipient_) {
        require(feeRecipient_ != address(0), "fee recipient is zero");
        require(feeBps_ <= MAX_FEE_BPS, "fee above 10%");
        owner = msg.sender;
        feeBps = feeBps_;
        feeRecipient = feeRecipient_;
    }

    function setFee(uint256 feeBps_, address feeRecipient_) external onlyOwner {
        require(feeRecipient_ != address(0), "fee recipient is zero");
        require(feeBps_ <= MAX_FEE_BPS, "fee above 10%");
        feeBps = feeBps_;
        feeRecipient = feeRecipient_;
        emit FeeUpdated(feeBps_, feeRecipient_);
    }

    /// @notice List a token you own. The marketplace must be approved for it.
    function list(address nft, uint256 tokenId, uint256 price) external {
        require(price > 0, "price is zero");
        require(price <= type(uint96).max, "price too large");
        IERC721 token = IERC721(nft);
        require(token.ownerOf(tokenId) == msg.sender, "wrong owner");
        require(
            token.isApprovedForAll(msg.sender, address(this)) || token.getApproved(tokenId) == address(this),
            "marketplace not approved"
        );
        listings[nft][tokenId] = Listing({seller: msg.sender, price: uint96(price), active: true});
        emit Listed(nft, tokenId, msg.sender, price);
    }

    /// @notice Buy a listed token for exactly its price.
    function buy(address nft, uint256 tokenId) external payable nonReentrant {
        Listing memory listing = listings[nft][tokenId];
        require(listing.active, "not listed");
        require(msg.value == listing.price, "wrong payment");

        // Effects before interactions: the listing is gone before any call out.
        delete listings[nft][tokenId];

        uint256 price = listing.price;
        uint256 fee = (price * feeBps) / 10000;
        (address royaltyReceiver, uint256 royalty) = _royalty(nft, tokenId, price);
        require(royalty + fee <= price, "fees exceed price");
        uint256 proceeds = price - royalty - fee;

        IERC721(nft).transferFrom(listing.seller, msg.sender, tokenId);

        if (royalty > 0) {
            _pay(royaltyReceiver, royalty);
        }
        if (fee > 0) {
            _pay(feeRecipient, fee);
        }
        _pay(listing.seller, proceeds);

        emit Purchased(nft, tokenId, msg.sender, price, royalty, royaltyReceiver, fee);
    }

    /// @notice Withdraw a listing that has not sold. Only the seller.
    function cancel(address nft, uint256 tokenId) external {
        Listing memory listing = listings[nft][tokenId];
        require(listing.active, "not listed");
        require(listing.seller == msg.sender, "not the seller");
        delete listings[nft][tokenId];
        emit Cancelled(nft, tokenId);
    }

    function _royalty(address nft, uint256 tokenId, uint256 price)
        private
        view
        returns (address receiver, uint256 amount)
    {
        // A collection that does not implement EIP-2981 pays no royalty, which
        // is the standard's own rule, not a bug to work around.
        try IERC2981(nft).royaltyInfo(tokenId, price) returns (address receiver_, uint256 amount_) {
            if (receiver_ != address(0) && amount_ > 0 && amount_ <= price) {
                return (receiver_, amount_);
            }
            return (address(0), 0);
        } catch {
            return (address(0), 0);
        }
    }

    function _pay(address to, uint256 amount) private {
        require(to != address(0), "pay the zero address");
        (bool ok, ) = payable(to).call{value: amount}("");
        require(ok, "payment failed");
    }
}
